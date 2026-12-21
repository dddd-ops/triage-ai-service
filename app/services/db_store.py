"""保存係（第3期-2・2026-12-16・No.80）。PostgreSQL（pgvector）とのやり取りをこのファイルに閉じ込める。

SQL を持つのはこのファイルだけ。検索係（retrieval_service）・監査ログ（core/audit_log）・入口（routers）は
下の Store の呼び出し口だけを使う。単体テストはメモリ上の代役（tests/fakes.py）に差し替える。

DB の約束（docs/データ層_設計メモ.md 3章）:
  ② 値はすべてパラメータで渡す。SQL 文はこのファイルの定数で、f-string や連結で組まない
  ③ 上位k件は埋め込み表と文書表の JOIN で1本の SQL で取る（ループの中で1件ずつ引かない）
  ⑤ 接続は処理1回ごとに開いて閉じる。1回の処理が1つのトランザクション（成功で確定、例外で取り消し）
  ⑨ アプリ用ロール（triage_app）で接続する。監査ログと会話ログは追加と参照だけが許されている
"""

import json
from contextlib import contextmanager
from typing import Any, Iterator, Protocol, Sequence

from loguru import logger

from app.core.config import settings

APP_ROLE = "triage_app"  # 権限は db/migrations/001_init.sql でこの名前に付与している
DOC_KINDS = ("ticket", "article")

# 類似度 = 1 − 余弦距離（<=> は pgvector の余弦距離演算子）。下限は丸める前の値で判定する（改修前と同じ）。
# 同点は ID の昇順（改修前は JSON の並び順＝ID 順で安定していた）。
# 2026-12-17: 距離は LATERAL で1回だけ計算し、NaN を類似度 0 に直す。pgvector は「どちらかが全部 0 のベクトル」の
# 余弦距離を NaN で返し、PostgreSQL は NaN をどの数より大きいと扱うため、直さないと下限（>= 0.40）を通ってしまう。
# 改修前の Python の定義（core/similarity.py：ゼロベクトルなら 0.0）に合わせる。本物の埋め込みでは起きないが、
# tests_db の SQL 確認（偽の埋め込み）で見つかった。
_SEARCH_SQL = {
    "ticket": """
        SELECT id, title, content, category, urgency, customer_tier,
               resolution_summary, resolution_time_hours, resolved_at, similarity
          FROM (
                SELECT t.id, t.title, t.content, t.category, t.urgency, t.customer_tier,
                       t.resolution_summary, t.resolution_time_hours,
                       to_char(t.resolved_at, 'YYYY-MM-DD') AS resolved_at,
                       CASE WHEN x.distance = 'NaN'::float8 THEN 0.0 ELSE 1 - x.distance END AS similarity
                  FROM past_tickets t
                  JOIN embeddings e ON e.ticket_id = t.id AND e.model = %s
                 CROSS JOIN LATERAL (SELECT e.embedding <=> %s::vector AS distance) x
               ) scored
         WHERE similarity >= %s
         ORDER BY similarity DESC, id
         LIMIT %s
    """,
    "article": """
        SELECT id, title, category, content, tags, updated_at, similarity
          FROM (
                SELECT a.id, a.title, a.category, a.content, a.tags::text AS tags,
                       to_char(a.updated_at, 'YYYY-MM-DD') AS updated_at,
                       CASE WHEN x.distance = 'NaN'::float8 THEN 0.0 ELSE 1 - x.distance END AS similarity
                  FROM knowledge_articles a
                  JOIN embeddings e ON e.article_id = a.id AND e.model = %s
                 CROSS JOIN LATERAL (SELECT e.embedding <=> %s::vector AS distance) x
               ) scored
         WHERE similarity >= %s
         ORDER BY similarity DESC, id
         LIMIT %s
    """,
}

# 実行計画の確認用（設計メモ 3章 ④）。検索 SQL の定数の前に EXPLAIN を付けただけで、値の渡し方は同じ
_EXPLAIN_SEARCH_SQL = {kind: "EXPLAIN (ANALYZE, BUFFERS) " + sql for kind, sql in _SEARCH_SQL.items()}

_LIST_DOCUMENTS_SQL = """
    SELECT 'ticket' AS kind, id, title, content FROM past_tickets
    UNION ALL
    SELECT 'article' AS kind, id, title, content FROM knowledge_articles
    ORDER BY kind DESC, id
"""

_EMBEDDING_HASHES_SQL = """
    SELECT CASE WHEN ticket_id IS NOT NULL THEN 'ticket' ELSE 'article' END AS kind,
           COALESCE(ticket_id, article_id) AS doc_id,
           content_hash
      FROM embeddings
     WHERE model = %s
"""

_UPSERT_EMBEDDING_SQL = {
    "ticket": """
        INSERT INTO embeddings (ticket_id, model, content_hash, embedding)
        VALUES (%s, %s, %s, %s::vector)
        ON CONFLICT (ticket_id, model)
        DO UPDATE SET content_hash = EXCLUDED.content_hash, embedding = EXCLUDED.embedding
    """,
    "article": """
        INSERT INTO embeddings (article_id, model, content_hash, embedding)
        VALUES (%s, %s, %s, %s::vector)
        ON CONFLICT (article_id, model)
        DO UPDATE SET content_hash = EXCLUDED.content_hash, embedding = EXCLUDED.embedding
    """,
}

_INSERT_CONVERSATION_SQL = """
    INSERT INTO conversation_logs (analysis_id, ticket_title, ticket_content, result)
    VALUES (%s, %s, %s, %s::jsonb)
"""

_INSERT_DECISION_SQL = """
    INSERT INTO audit_decisions
           (recorded_at, analysis_id, decision, reason, category_hash, response_hash, edited)
    VALUES (%s::timestamptz, %s, %s, %s, %s, %s, %s)
"""

_FOREIGN_KEY_VIOLATION = "23503"  # PostgreSQL のエラーコード（外部キー違反）


class StoreUnavailableError(Exception):
    """DB に接続できない。入口は 503 で返す"""


class UnknownAnalysisError(Exception):
    """会話ログに無い analysis_id への判定。入口は 404 で返す"""


class Store(Protocol):
    """保存係の呼び出し口。本物は DbStore、単体テストは tests/fakes.py の FakeStore"""

    def ping(self) -> None: ...

    def list_documents(self) -> list[dict]: ...

    def embedding_hashes(self, model: str) -> dict[tuple[str, str], str]: ...

    def upsert_embeddings(self, model: str, rows: list[tuple[str, str, str, list[float]]]) -> None: ...

    def search(self, kind: str, model: str, query_vec: list[float], k: int, min_similarity: float) -> list[dict]: ...

    def insert_conversation(self, analysis_id: str, ticket_title: str, ticket_content: str, result: dict) -> None: ...

    def insert_decision(self, record: dict[str, Any]) -> None: ...


def vector_literal(vec: Sequence[float]) -> str:
    """ベクトルを pgvector の文字列表現（[0.1,0.2,...]）にする。SQL へはパラメータとして渡し、::vector で型を付ける"""
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


def sqlstate_of(error: BaseException) -> str:
    """DB ドライバの例外から PostgreSQL のエラーコード（5文字）を取り出す。取れなければ空文字"""
    detail = error.args[0] if error.args else None
    if isinstance(detail, dict):
        return str(detail.get("C", ""))
    return ""


class DbStore:
    """PostgreSQL の保存係。接続先は .env の DB_HOST・DB_PORT・DB_NAME・DB_APP_PASSWORD"""

    def __init__(self, user: str = APP_ROLE, password: str | None = None) -> None:
        self._user = user
        self._password = settings.DB_APP_PASSWORD if password is None else password

    @contextmanager
    def _cursor(self) -> Iterator[Any]:
        """接続を開き、カーソルを渡し、成功なら確定・例外なら取り消して閉じる（1回の処理＝1トランザクション）"""
        import pg8000.dbapi  # 遅延 import：単体テスト（代役を使う）では DB ドライバを読み込まない

        try:
            conn = pg8000.dbapi.connect(
                user=self._user,
                password=self._password,
                host=settings.DB_HOST,
                port=settings.DB_PORT,
                database=settings.DB_NAME,
                timeout=settings.DB_TIMEOUT_SECONDS,
            )
        except Exception as e:
            # 接続の失敗はドライバや OS によって例外の型が分かれる（接続拒否・時間切れ・認証失敗）。
            # 入口が 503 を返せるように1つの型へ寄せる。内容はログに残す（パスワードは含まれない）
            logger.error("DB に接続できません", host=settings.DB_HOST, port=settings.DB_PORT, error=str(e))
            raise StoreUnavailableError(str(e)) from e
        try:
            cur = conn.cursor()
            yield cur
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _rows(cur: Any) -> list[dict]:
        names = [c[0] for c in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]

    def ping(self) -> None:
        with self._cursor() as cur:
            cur.execute("SELECT 1")

    def list_documents(self) -> list[dict]:
        with self._cursor() as cur:
            cur.execute(_LIST_DOCUMENTS_SQL)
            return self._rows(cur)

    def embedding_hashes(self, model: str) -> dict[tuple[str, str], str]:
        with self._cursor() as cur:
            cur.execute(_EMBEDDING_HASHES_SQL, (model,))
            return {(r["kind"], r["doc_id"]): r["content_hash"] for r in self._rows(cur)}

    def upsert_embeddings(self, model: str, rows: list[tuple[str, str, str, list[float]]]) -> None:
        with self._cursor() as cur:
            for kind, doc_id, content_hash, vector in rows:
                cur.execute(_UPSERT_EMBEDDING_SQL[kind], (doc_id, model, content_hash, vector_literal(vector)))

    def search(self, kind: str, model: str, query_vec: list[float], k: int, min_similarity: float) -> list[dict]:
        q = vector_literal(query_vec)
        with self._cursor() as cur:
            cur.execute(_SEARCH_SQL[kind], (model, q, min_similarity, k))
            rows = self._rows(cur)
        for r in rows:
            r["similarity"] = float(r["similarity"])
            if "tags" in r:
                r["tags"] = json.loads(r["tags"])
        return rows

    def explain_search(self, kind: str, model: str, query_vec: list[float], k: int, min_similarity: float) -> list[str]:
        """検索 SQL の実行計画（EXPLAIN ANALYZE）を行のリストで返す。手順書に貼る確認用で、アプリの処理では使わない"""
        q = vector_literal(query_vec)
        with self._cursor() as cur:
            cur.execute(_EXPLAIN_SEARCH_SQL[kind], (model, q, min_similarity, k))
            return [row[0] for row in cur.fetchall()]

    def insert_conversation(self, analysis_id: str, ticket_title: str, ticket_content: str, result: dict) -> None:
        with self._cursor() as cur:
            cur.execute(
                _INSERT_CONVERSATION_SQL,
                (analysis_id, ticket_title, ticket_content, json.dumps(result, ensure_ascii=False)),
            )

    def insert_decision(self, record: dict[str, Any]) -> None:
        try:
            with self._cursor() as cur:
                cur.execute(
                    _INSERT_DECISION_SQL,
                    (
                        record["recorded_at"],
                        record["analysis_id"],
                        record["decision"],
                        record["reason"],
                        record["category_hash"],
                        record["response_hash"],
                        record["edited"],
                    ),
                )
        except StoreUnavailableError:
            raise
        except Exception as e:
            # 外部キー違反（会話ログに無い ID）だけを 404 用の型に変える。それ以外はそのまま上げる
            if sqlstate_of(e) == _FOREIGN_KEY_VIOLATION:
                raise UnknownAnalysisError(record["analysis_id"]) from e
            raise
