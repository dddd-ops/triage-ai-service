"""DB の約束が実際に効いているかの確認（第3期-2・2026-12-17・No.80）。LLM も埋め込み API も呼ばない。

使い方（リポジトリ直下で。先に docker compose up -d db と scripts\\migrate_json_to_db.py）:
    .venv\\Scripts\\python.exe scripts\\verify_db_rules.py

確かめること（docs/データ層_設計メモ.md 3章・4章）:
  権限  アプリ用ロールは、監査ログ・会話ログの更新と削除、文書表への書き込みができない（⑨）
  制約  理由の無い差し戻し・会話ログに無い ID への判定を、DB が拒否する（①）
  入口  /v1/analysis で会話ログ1件、/decision で監査ログ1件。二重押しは全件残り、ビューが最新を返す（⑥）。
        会話ログに無い ID は 404

入口の確認では司令塔（LLM を呼ぶ部分）だけを代役に差し替え、保存係は本物の DB を使う。
確認用に入れた行（analysis_id が verify- で始まる）は、最後に所有者ロールで消す。
1つでも期待と違えば終了コード 1。

2026-12-26 第3期-3（No.81）: 承認が CRM への書き戻しを伴うようになったため、このスクリプトでは CRM への送信係を
「接続先が未設定」の状態に差し替える（どこにも送らない。手元のモック CRM に確認用の記録を作らない）。
書き戻しそのものの確認は scripts/verify_crm_writeback.py。ここでは会話ログに問合せ番号が残ることを1項目足した。
"""

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.routers.analysis import get_crm_client, get_orchestrator  # noqa: E402
from app.services.crm_client import CrmClient  # noqa: E402
from app.services.db_store import DbStore, sqlstate_of  # noqa: E402
from scripts.migrate_json_to_db import _connect_owner  # noqa: E402

PERMISSION_DENIED = "42501"
CHECK_VIOLATION = "23514"
FOREIGN_KEY_VIOLATION = "23503"
HASH = "0" * 64

_INSERT_DECISION_RAW_SQL = """
    INSERT INTO audit_decisions
           (recorded_at, analysis_id, decision, reason, category_hash, response_hash, edited)
    VALUES (now(), %s, %s, %s, %s, %s, false)
"""


class _Orchestrator:
    """司令塔の代役。LLM を呼ばず、決まった結果を返す"""

    def __init__(self, analysis_id: str) -> None:
        self.analysis_id = analysis_id

    async def run_autonomous_analysis(self, **kwargs):
        return {
            "orchestration_id": self.analysis_id,
            "status": "completed",
            "results": {
                "classification": {
                    "success": True,
                    "result": {"category": "how_to", "confidence": 0.9},
                    "quality": {"verdict": "ok", "notes": [], "hints": []},
                    "retry_count": 0,
                }
            },
        }


def _sqlstate_when(store: DbStore, sql: str, params: tuple = ()) -> str:
    """アプリ用ロールで SQL を1本実行し、拒否されたときのエラーコードを返す（通ってしまったら 'OK'）。
    通った場合も確定させずに取り消す"""
    try:
        with store._cursor() as cur:
            cur.execute(sql, params)
            raise _Rollback()
    except _Rollback:
        return "OK"
    except Exception as e:  # ここでは「どのコードで拒否されたか」を見るのが目的。内容は結果表に出す
        return sqlstate_of(e) or type(e).__name__


class _Rollback(Exception):
    """確認用の SQL を確定させないための合図"""


def main() -> None:
    store = DbStore()
    run = uuid.uuid4().hex[:8]
    aid = f"verify-{run}"
    rows: list[tuple[str, str, str, bool]] = []  # (区分, 確認, 実際, 合否)

    def check(group: str, name: str, actual: object, expected: object) -> None:
        rows.append((group, name, str(actual), actual == expected))

    # ---- 入口（司令塔だけ代役、保存係は本物） ----
    app.dependency_overrides[get_orchestrator] = lambda: _Orchestrator(aid)
    app.dependency_overrides[get_crm_client] = lambda: CrmClient(base_url="", api_key="")  # どこにも送らない
    try:
        client = TestClient(app)
        res = client.post(
            "/v1/analysis",
            json={
                "ticket_id": 1,
                "analysis_types": ["classification"],
                "ticket_title": "動作確認",
                "ticket_content": "DB の約束の確認用（架空）",
                "user_email": "verify@example.com",
            },
        )
        check("入口", "/v1/analysis が 200 を返す", res.status_code, 200)
        res = client.post(f"/v1/analysis/{aid}/decision", json={"decision": "approved", "category": "how_to"})
        check(
            "入口",
            "承認が 200 で、書き先の表示が db:audit_decisions",
            res.json().get("audit_log_path"),
            "db:audit_decisions",
        )
        res = client.post(f"/v1/analysis/{aid}/decision", json={"decision": "rejected", "reason": "確認用の訂正"})
        check("入口", "同じ ID への2回目（差し戻し）も 200", res.status_code, 200)
        res = client.post(f"/v1/analysis/verify-none-{run}/decision", json={"decision": "approved"})
        check("入口", "会話ログに無い ID は 404", res.status_code, 404)
    finally:
        app.dependency_overrides.clear()

    with store._cursor() as cur:
        cur.execute(
            "SELECT ticket_title, result::text LIKE %s, ticket_id FROM conversation_logs WHERE analysis_id = %s",
            ("%verify@example.com%", aid),
        )
        log = cur.fetchall()
        cur.execute("SELECT count(*) FROM audit_decisions WHERE analysis_id = %s", (aid,))
        n_decisions = cur.fetchone()[0]
        cur.execute("SELECT decision FROM audit_decisions_latest WHERE analysis_id = %s", (aid,))
        latest = cur.fetchone()[0]
    check("入口", "会話ログが1件（件名が原文で残る）", [r[0] for r in log], ["動作確認"])
    check("入口", "会話ログにメールアドレスが残らない", [r[1] for r in log], [False])
    check("入口", "会話ログに問合せ番号が残る", [r[2] for r in log], [1])
    check("入口", "監査ログは2件とも残る（二重押しを弾かない）", n_decisions, 2)
    check("入口", "ビュー audit_decisions_latest は最新（差し戻し）を返す", latest, "rejected")

    # ---- 制約（DB が拒否する） ----
    check(
        "制約",
        "理由の無い差し戻しは CHECK 違反",
        _sqlstate_when(store, _INSERT_DECISION_RAW_SQL, (aid, "rejected", "  ", HASH, HASH)),
        CHECK_VIOLATION,
    )
    check(
        "制約",
        "承認区分が2値以外は CHECK 違反",
        _sqlstate_when(store, _INSERT_DECISION_RAW_SQL, (aid, "maybe", "", HASH, HASH)),
        CHECK_VIOLATION,
    )
    check(
        "制約",
        "ハッシュが64文字の16進でなければ CHECK 違反",
        _sqlstate_when(store, _INSERT_DECISION_RAW_SQL, (aid, "approved", "", "abc", HASH)),
        CHECK_VIOLATION,
    )
    check(
        "制約",
        "会話ログに無い ID は外部キー違反",
        _sqlstate_when(store, _INSERT_DECISION_RAW_SQL, (f"verify-none-{run}", "approved", "", HASH, HASH)),
        FOREIGN_KEY_VIOLATION,
    )

    # ---- 権限（アプリ用ロールには許されていない操作） ----
    denied = [
        ("監査ログの更新", "UPDATE audit_decisions SET reason = 'x' WHERE analysis_id = %s", (aid,)),
        ("監査ログの削除", "DELETE FROM audit_decisions WHERE analysis_id = %s", (aid,)),
        ("会話ログの更新", "UPDATE conversation_logs SET ticket_title = 'x' WHERE analysis_id = %s", (aid,)),
        ("会話ログの削除", "DELETE FROM conversation_logs WHERE analysis_id = %s", (aid,)),
        ("過去チケットの更新", "UPDATE past_tickets SET title = 'x' WHERE id = %s", ("T01",)),
        ("ナレッジ記事の削除", "DELETE FROM knowledge_articles WHERE id = %s", ("KB-001",)),
        ("表の削除", "DROP TABLE embeddings", ()),
    ]
    for name, sql, params in denied:
        check("権限", f"{name}は拒否される", _sqlstate_when(store, sql, params), PERMISSION_DENIED)

    # ---- 後始末（所有者ロール。確認用の行だけ消す） ----
    conn = _connect_owner()
    try:
        cur = conn.cursor()
        # 書き戻しの記録は監査ログを参照しているので、先に消す（第3期-3）
        cur.execute("DELETE FROM crm_writebacks WHERE analysis_id LIKE %s", ("verify-%",))
        cur.execute("DELETE FROM audit_decisions WHERE analysis_id LIKE %s", ("verify-%",))
        cur.execute("DELETE FROM conversation_logs WHERE analysis_id LIKE %s", ("verify-%",))
        conn.commit()
    finally:
        conn.close()

    print("| 区分 | 確認 | 実際 | 結果 |")
    print("|---|---|---|---|")
    for group, name, actual, ok in rows:
        print(f"| {group} | {name} | {actual} | {'合格' if ok else '不合格'} |")
    passed = sum(ok for *_, ok in rows)
    print(f"\n{passed}/{len(rows)} 合格")
    if passed != len(rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
