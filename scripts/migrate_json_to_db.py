"""スキーマの適用と、JSON から DB へのデータ投入（第3期-2・2026-12-16・No.80）。

使い方（リポジトリ直下で。先に docker compose up -d db）:
    .venv\\Scripts\\python.exe scripts\\migrate_json_to_db.py
    .venv\\Scripts\\python.exe scripts\\migrate_json_to_db.py --down 001_init --yes   （全表を消して戻す）

やること（全部で1つのトランザクション。途中で失敗したら何も変わらない。設計メモ 3章 ⑤）:
  1. アプリ用ロール triage_app を作る（あればパスワードを .env の DB_APP_PASSWORD に揃える）
  2. db/migrations の未適用のスキーマ変更を番号順に適用し、schema_migrations 表に記録する（⑦）
  3. db/seed の過去チケット・ナレッジ記事を入れる（何度流しても同じ結果。seed から消えた文書は DB からも消す）
  4. db/seed/embeddings_cache.json があれば、本文のハッシュとモデル名が合う埋め込みだけ入れる（⑧。
     合わない・無い分は、アプリが最初の検索のときに埋め込み API を呼んで作る）

接続は所有者ロール triage_owner（.env の DB_OWNER_PASSWORD）。アプリ（API）はこのロールを使わない。
LLM も埋め込み API も呼ばない。
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import settings  # noqa: E402
from app.services.db_store import _UPSERT_EMBEDDING_SQL, APP_ROLE, vector_literal  # noqa: E402
from app.services.retrieval_service import _doc_text, _hash  # noqa: E402

OWNER_ROLE = "triage_owner"
MIGRATIONS_DIR = ROOT / "db" / "migrations"
SEED_DIR = ROOT / "db" / "seed"

_CREATE_MIGRATIONS_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version    text PRIMARY KEY,
        applied_at timestamptz NOT NULL DEFAULT now()
    )
"""

_UPSERT_TICKET_SQL = """
    INSERT INTO past_tickets
           (id, title, content, category, urgency, customer_tier,
            resolution_summary, resolution_time_hours, resolved_at)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::date)
    ON CONFLICT (id) DO UPDATE SET
           title = EXCLUDED.title, content = EXCLUDED.content, category = EXCLUDED.category,
           urgency = EXCLUDED.urgency, customer_tier = EXCLUDED.customer_tier,
           resolution_summary = EXCLUDED.resolution_summary,
           resolution_time_hours = EXCLUDED.resolution_time_hours, resolved_at = EXCLUDED.resolved_at
"""

_UPSERT_ARTICLE_SQL = """
    INSERT INTO knowledge_articles (id, title, category, content, tags, updated_at)
    VALUES (%s, %s, %s, %s, %s::jsonb, %s::date)
    ON CONFLICT (id) DO UPDATE SET
           title = EXCLUDED.title, category = EXCLUDED.category, content = EXCLUDED.content,
           tags = EXCLUDED.tags, updated_at = EXCLUDED.updated_at
"""

_DELETE_MISSING_TICKETS_SQL = "DELETE FROM past_tickets WHERE id <> ALL(%s::text[])"
_DELETE_MISSING_ARTICLES_SQL = "DELETE FROM knowledge_articles WHERE id <> ALL(%s::text[])"

_COUNTS_SQL = """
    SELECT (SELECT count(*) FROM past_tickets)       AS past_tickets,
           (SELECT count(*) FROM knowledge_articles) AS knowledge_articles,
           (SELECT count(*) FROM embeddings)         AS embeddings,
           (SELECT count(*) FROM conversation_logs)  AS conversation_logs,
           (SELECT count(*) FROM audit_decisions)    AS audit_decisions
"""


# ---- DB を使わない部分（tests/test_db_scripts.py の対象） ------------------------------


def migration_versions(directory: Path) -> list[str]:
    """スキーマ変更ファイルの版（拡張子なしの名前）を番号順に返す。戻し用の *.down.sql は含めない"""
    return sorted(p.stem for p in Path(directory).glob("*.sql") if not p.name.endswith(".down.sql"))


def pending_migrations(versions: list[str], applied: set[str]) -> list[str]:
    """まだ適用していない版を番号順に返す"""
    return [v for v in sorted(versions) if v not in applied]


def ticket_params(doc: dict) -> tuple:
    """過去チケット1件を _UPSERT_TICKET_SQL のパラメータの順に並べる"""
    return (
        doc["id"],
        doc["title"],
        doc["content"],
        doc["category"],
        doc["urgency"],
        doc["customer_tier"],
        doc["resolution_summary"],
        float(doc["resolution_time_hours"]),
        doc["resolved_at"],
    )


def article_params(doc: dict) -> tuple:
    """ナレッジ記事1件を _UPSERT_ARTICLE_SQL のパラメータの順に並べる（tags は JSON 文字列）"""
    return (
        doc["id"],
        doc["title"],
        doc["category"],
        doc["content"],
        json.dumps(doc.get("tags", []), ensure_ascii=False),
        doc["updated_at"],
    )


def embedding_rows(
    tickets: list[dict], articles: list[dict], cache: dict | None, model: str
) -> list[tuple[str, str, str, list[float]]]:
    """埋め込みキャッシュのうち DB へ移してよい行（kind, id, hash, vector）を返す。

    移すのは「キャッシュのモデル名が今の設定と同じ」かつ「キャッシュのハッシュが今の本文のハッシュと同じ」ものだけ。
    """
    if not cache or cache.get("model") != model:
        return []
    items = cache.get("items", {})
    rows = []
    for kind, docs in (("ticket", tickets), ("article", articles)):
        for d in docs:
            h = _hash(_doc_text(d))
            cached = items.get(d["id"])
            if cached and cached.get("hash") == h:
                rows.append((kind, d["id"], h, cached["vector"]))
    return rows


# ---- DB を使う部分 -------------------------------------------------------------------


def _load_seed() -> tuple[list[dict], list[dict], dict | None]:
    tickets = json.loads((SEED_DIR / "past_tickets.json").read_text(encoding="utf-8"))
    articles = json.loads((SEED_DIR / "knowledge_articles.json").read_text(encoding="utf-8"))
    cache_path = SEED_DIR / "embeddings_cache.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else None
    return tickets, articles, cache


def _connect_owner() -> Any:
    import pg8000.dbapi

    if not settings.DB_OWNER_PASSWORD or not settings.DB_APP_PASSWORD:
        raise SystemExit(".env に DB_OWNER_PASSWORD と DB_APP_PASSWORD を設定してください（.env.example 参照）")
    if settings.DB_OWNER_PASSWORD == settings.DB_APP_PASSWORD:
        raise SystemExit("DB_OWNER_PASSWORD と DB_APP_PASSWORD は別の値にしてください")
    return pg8000.dbapi.connect(
        user=OWNER_ROLE,
        password=settings.DB_OWNER_PASSWORD,
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        database=settings.DB_NAME,
        timeout=30,
    )


def _ensure_app_role(cur: Any) -> None:
    """アプリ用ロールを作る／パスワードを揃える。

    CREATE ROLE・ALTER ROLE はパスワードをパラメータで渡せない（PostgreSQL の仕様）。
    そのため、ドライバの literal() で SQL の文字列として安全な形に直してから文に入れる。
    ロール名は定数で、外から来る値はパスワードだけ。この1か所以外で SQL を組み立てない（設計メモ 3章 ②）。
    """
    from pg8000.native import literal

    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,))
    verb = "ALTER" if cur.fetchone() else "CREATE"
    cur.execute(f"{verb} ROLE {APP_ROLE} LOGIN PASSWORD {literal(settings.DB_APP_PASSWORD)}")


def migrate() -> None:
    tickets, articles, cache = _load_seed()
    conn = _connect_owner()
    try:
        cur = conn.cursor()
        _ensure_app_role(cur)
        cur.execute(_CREATE_MIGRATIONS_TABLE_SQL)
        cur.execute("SELECT version FROM schema_migrations")
        applied = {r[0] for r in cur.fetchall()}
        todo = pending_migrations(migration_versions(MIGRATIONS_DIR), applied)
        for version in todo:
            # 引数なしの execute は、ファイルの中の複数の文をまとめて実行する（値の差し込みは無い）
            cur.execute((MIGRATIONS_DIR / f"{version}.sql").read_text(encoding="utf-8"))
            cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))

        for d in tickets:
            cur.execute(_UPSERT_TICKET_SQL, ticket_params(d))
        for d in articles:
            cur.execute(_UPSERT_ARTICLE_SQL, article_params(d))
        cur.execute(_DELETE_MISSING_TICKETS_SQL, ([d["id"] for d in tickets],))
        cur.execute(_DELETE_MISSING_ARTICLES_SQL, ([d["id"] for d in articles],))

        rows = embedding_rows(tickets, articles, cache, settings.EMBEDDING_MODEL)
        for kind, doc_id, content_hash, vector in rows:
            cur.execute(
                _UPSERT_EMBEDDING_SQL[kind], (doc_id, settings.EMBEDDING_MODEL, content_hash, vector_literal(vector))
            )

        cur.execute(_COUNTS_SQL)
        names = [c[0] for c in cur.description]
        counts = dict(zip(names, cur.fetchone(), strict=True))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()

    print(f"適用したスキーマ変更: {todo or 'なし（適用済み）'}")
    print(f"seed: チケット {len(tickets)} 件 / 記事 {len(articles)} 件 / キャッシュから移した埋め込み {len(rows)} 件")
    print("DB の件数:")
    for name, n in counts.items():
        print(f"  {name:<20} {n}")
    missing = len(tickets) + len(articles) - counts["embeddings"]
    if missing > 0:
        print(f"埋め込みが無い文書が {missing} 件あります。最初の検索のときに埋め込み API で作られます")


def migrate_down(version: str) -> None:
    down = MIGRATIONS_DIR / f"{version}.down.sql"
    if not down.exists():
        raise SystemExit(f"戻し用のファイルがありません: {down}")
    conn = _connect_owner()
    try:
        cur = conn.cursor()
        cur.execute(down.read_text(encoding="utf-8"))
        cur.execute(_CREATE_MIGRATIONS_TABLE_SQL)
        cur.execute("DELETE FROM schema_migrations WHERE version = %s", (version,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    print(f"戻しました: {version}")


def main() -> None:
    parser = argparse.ArgumentParser(description="スキーマの適用と JSON→DB のデータ投入")
    parser.add_argument("--down", metavar="VERSION", help="指定した版を戻す（例: 001_init）。データも消える")
    parser.add_argument("--yes", action="store_true", help="--down の実行を確認済みとして進める")
    args = parser.parse_args()
    if args.down:
        if not args.yes:
            raise SystemExit("--down は表とデータを消します。実行するには --yes を付けてください")
        migrate_down(args.down)
    else:
        migrate()


if __name__ == "__main__":
    main()
