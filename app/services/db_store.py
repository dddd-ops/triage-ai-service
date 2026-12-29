"""保存係（第3期-2・2026-12-16・No.80）。PostgreSQL（pgvector）とのやり取りをこのファイルに閉じ込める。

SQL を持つのはこのファイルだけ。検索係（retrieval_service）・監査ログ（core/audit_log）・入口（routers）は
下の Store の呼び出し口だけを使う。単体テストはメモリ上の代役（tests/fakes.py）に差し替える。

DB の約束（docs/データ層_設計メモ.md 3章）:
  ② 値はすべてパラメータで渡す。SQL 文はこのファイルの定数で、f-string や連結で組まない
  ③ 上位k件は埋め込み表と文書表の JOIN で1本の SQL で取る（ループの中で1件ずつ引かない）
  ⑤ 接続は処理1回ごとに開いて閉じる。1回の処理が1つのトランザクション（成功で確定、例外で取り消し）
  ⑨ アプリ用ロール（triage_app）で接続する。監査ログと会話ログは追加と参照だけが許されている

2026-12-26 第3期-3（No.81）: 書き戻しの記録（crm_writebacks 表）と、会話ログの問合せ番号（ticket_id）を足した。
判定の記録と書き戻しの記録は1つのトランザクションで追加する（record_decision）。CRM への送信はこのファイルでは
行わない（HTTP は app/services/crm_client.py）。約束は docs/書き戻し_設計メモ.md 3章。
"""

import json
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Protocol, Sequence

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
    INSERT INTO conversation_logs (analysis_id, ticket_title, ticket_content, result, ticket_id)
    VALUES (%s, %s, %s, %s::jsonb, %s)
"""

_INSERT_DECISION_SQL = """
    INSERT INTO audit_decisions
           (recorded_at, analysis_id, decision, reason, category_hash, response_hash, edited)
    VALUES (%s::timestamptz, %s, %s, %s, %s, %s, %s)
    RETURNING id
"""

# ---- 書き戻し（第3期-3）。SQL はここに置き、どれを送るかの規則は app/core/crm_writeback.py が決める ----

_TICKET_ID_OF_ANALYSIS_SQL = "SELECT ticket_id FROM conversation_logs WHERE analysis_id = %s"

# その問合せ番号の書き戻しの記録のうち最新の1件（状態を問わない）。差し戻しを取り消しとして送るかの判断に使う
_LAST_WRITEBACK_OF_TICKET_SQL = """
    SELECT id, analysis_id, action, status
      FROM crm_writebacks
     WHERE ticket_id = %s
     ORDER BY id DESC
     LIMIT 1
"""

# 同じ問合せ番号の、まだ送っていない古い行を「置き換え済み」にする（新しい行だけを送るため）。送信内容は空にする
_SUPERSEDE_UNSENT_SQL = """
    UPDATE crm_writebacks
       SET status = 'superseded', payload = NULL, updated_at = now()
     WHERE ticket_id = %s AND status IN ('pending', 'failed')
"""

_INSERT_WRITEBACK_SQL = """
    INSERT INTO crm_writebacks
           (decision_id, analysis_id, ticket_id, action, idempotency_key, payload_hash, payload)
    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
    RETURNING id
"""

# 送信に成功したら、送信内容（回答案の原文）を空にする。未送信・失敗の行だけが対象
_MARK_WRITEBACK_SENT_SQL = """
    UPDATE crm_writebacks
       SET status = 'sent', crm_record_id = %s, payload = NULL, last_error = '',
           attempts = attempts + 1, updated_at = now()
     WHERE id = %s AND status IN ('pending', 'failed')
"""

_MARK_WRITEBACK_FAILED_SQL = """
    UPDATE crm_writebacks
       SET status = 'failed', last_error = %s, attempts = attempts + 1, updated_at = now()
     WHERE id = %s AND status IN ('pending', 'failed')
"""

_LIST_UNSENT_WRITEBACKS_SQL = """
    SELECT id, decision_id, analysis_id, ticket_id, action, idempotency_key, status, attempts,
           payload::text AS payload
      FROM crm_writebacks
     WHERE status IN ('pending', 'failed')
     ORDER BY id
"""

_LIST_WRITEBACKS_SQL = """
    SELECT id, decision_id, analysis_id, ticket_id, action, idempotency_key, payload_hash, status,
           crm_record_id, attempts, last_error, (payload IS NOT NULL) AS has_payload,
           to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS created_at,
           to_char(updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS updated_at
      FROM crm_writebacks
     ORDER BY id
"""

# 突き合わせ用。判定の全件に、会話ログの問合せ番号を付けて時刻順に返す（JOIN で1本）
_LIST_DECISIONS_WITH_TICKET_SQL = """
    SELECT d.id,
           to_char(d.recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS recorded_at,
           d.analysis_id, d.decision, c.ticket_id
      FROM audit_decisions d
      JOIN conversation_logs c ON c.analysis_id = d.analysis_id
     ORDER BY d.recorded_at, d.id
"""

# 問合せ番号1つの履歴（分析・判定・書き戻し）を時刻順に1本で返す。件名は返すが、本文と回答案は返さない
_TICKET_HISTORY_SQL = """
    SELECT to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS at, kind, analysis_id, detail
      FROM (
            SELECT c.created_at AS at, 1 AS ord, '分析' AS kind, c.analysis_id, c.ticket_title AS detail
              FROM conversation_logs c
             WHERE c.ticket_id = %s
            UNION ALL
            SELECT d.recorded_at, 2, '判定', d.analysis_id,
                   d.decision || CASE WHEN d.edited THEN '（回答案を編集）' ELSE '' END
                   || CASE WHEN d.reason <> '' THEN ' 理由: ' || d.reason ELSE '' END
              FROM audit_decisions d
              JOIN conversation_logs c ON c.analysis_id = d.analysis_id
             WHERE c.ticket_id = %s
            UNION ALL
            SELECT w.created_at, 3, '書き戻し', w.analysis_id,
                   w.action || ' / ' || w.status || ' / 試行 ' || w.attempts || ' 回'
                   || CASE WHEN w.crm_record_id <> '' THEN ' / ' || w.crm_record_id ELSE '' END
              FROM crm_writebacks w
             WHERE w.ticket_id = %s
           ) timeline
     ORDER BY at, ord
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

    def insert_conversation(
        self, analysis_id: str, ticket_title: str, ticket_content: str, result: dict, ticket_id: int = 0
    ) -> None: ...

    def record_decision(self, record: dict[str, Any], plan: "WritebackPlanner | None" = None) -> dict[str, Any]: ...

    def mark_writeback_sent(self, writeback_id: int, crm_record_id: str) -> None: ...

    def mark_writeback_failed(self, writeback_id: int, error: str) -> None: ...

    def list_unsent_writebacks(self) -> list[dict]: ...


# 書き戻しの計画を決める関数の型。(判定の id, 問合せ番号, その問合せ番号の最新の書き戻しの記録) を受け取り、
# 送るもの（action・idempotency_key・payload・payload_hash）か None を返す。中身は app/core/crm_writeback.py
WritebackPlanner = Callable[[int, int, dict[str, Any] | None], dict[str, Any] | None]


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

    def insert_conversation(
        self, analysis_id: str, ticket_title: str, ticket_content: str, result: dict, ticket_id: int = 0
    ) -> None:
        """会話ログを1件残す。ticket_id は問合せ番号（0 は不明。第3期-3 で追加）"""
        with self._cursor() as cur:
            cur.execute(
                _INSERT_CONVERSATION_SQL,
                (analysis_id, ticket_title, ticket_content, json.dumps(result, ensure_ascii=False), ticket_id),
            )

    def record_decision(self, record: dict[str, Any], plan: WritebackPlanner | None = None) -> dict[str, Any]:
        """判定を監査ログに1件追加し、CRM に送るものがあれば書き戻しの記録も同じトランザクションで追加する。

        plan が None なら監査ログだけ（第3期-2 までと同じ）。返り値は decision_id・ticket_id・writeback
        （追加した書き戻しの記録。無ければ None）。送信そのものは行わない（呼び出し側が CRM へ送り、
        mark_writeback_sent／mark_writeback_failed で結果を残す）。
        """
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
                decision_id = cur.fetchone()[0]
                cur.execute(_TICKET_ID_OF_ANALYSIS_SQL, (record["analysis_id"],))
                ticket_id = int(cur.fetchone()[0])
                writeback = None
                if plan is not None:
                    cur.execute(_LAST_WRITEBACK_OF_TICKET_SQL, (ticket_id,))
                    last_rows = self._rows(cur)
                    planned = plan(decision_id, ticket_id, last_rows[0] if last_rows else None)
                    if planned is not None:
                        cur.execute(_SUPERSEDE_UNSENT_SQL, (ticket_id,))
                        cur.execute(
                            _INSERT_WRITEBACK_SQL,
                            (
                                decision_id,
                                record["analysis_id"],
                                ticket_id,
                                planned["action"],
                                planned["idempotency_key"],
                                planned["payload_hash"],
                                json.dumps(planned["payload"], ensure_ascii=False),
                            ),
                        )
                        writeback = {
                            "id": cur.fetchone()[0],
                            "decision_id": decision_id,
                            "analysis_id": record["analysis_id"],
                            "ticket_id": ticket_id,
                            "action": planned["action"],
                            "idempotency_key": planned["idempotency_key"],
                            "payload": planned["payload"],
                        }
                return {"decision_id": decision_id, "ticket_id": ticket_id, "writeback": writeback}
        except StoreUnavailableError:
            raise
        except Exception as e:
            # 外部キー違反（会話ログに無い ID）だけを 404 用の型に変える。それ以外はそのまま上げる
            if sqlstate_of(e) == _FOREIGN_KEY_VIOLATION:
                raise UnknownAnalysisError(record["analysis_id"]) from e
            raise

    def mark_writeback_sent(self, writeback_id: int, crm_record_id: str) -> None:
        """書き戻し1件を送信済みにし、送信内容（原文）を空にする"""
        with self._cursor() as cur:
            cur.execute(_MARK_WRITEBACK_SENT_SQL, (crm_record_id, writeback_id))

    def mark_writeback_failed(self, writeback_id: int, error: str) -> None:
        """書き戻し1件を失敗（再送待ち）にする。送信内容は残す。error には原文を入れない"""
        with self._cursor() as cur:
            cur.execute(_MARK_WRITEBACK_FAILED_SQL, (error[:300], writeback_id))

    def list_unsent_writebacks(self) -> list[dict]:
        """まだ送っていない書き戻し（未送信・失敗）を古い順に返す。payload は dict に直す"""
        with self._cursor() as cur:
            cur.execute(_LIST_UNSENT_WRITEBACKS_SQL)
            rows = self._rows(cur)
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows

    def list_writebacks(self) -> list[dict]:
        """書き戻しの記録の全件（送信内容は返さず、持っているかどうかだけ）。突き合わせと確認用"""
        with self._cursor() as cur:
            cur.execute(_LIST_WRITEBACKS_SQL)
            return self._rows(cur)

    def list_decisions_with_ticket(self) -> list[dict]:
        """判定の全件に問合せ番号を付けて時刻順に返す。突き合わせ用"""
        with self._cursor() as cur:
            cur.execute(_LIST_DECISIONS_WITH_TICKET_SQL)
            return self._rows(cur)

    def ticket_history(self, ticket_id: int) -> list[dict]:
        """問合せ番号1つの履歴（分析・判定・書き戻し）を時刻順に返す。改善や不具合調査で問合せ単位に追うため"""
        with self._cursor() as cur:
            cur.execute(_TICKET_HISTORY_SQL, (ticket_id, ticket_id, ticket_id))
            return self._rows(cur)
