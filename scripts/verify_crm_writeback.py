"""書き戻しが設計どおりに動くかの確認（第3期-3・2026-12-26・No.81）。LLM も埋め込み API も呼ばない。

使い方（リポジトリ直下で。先に docker compose up -d db と scripts\\migrate_json_to_db.py）:
    .venv\\Scripts\\python.exe scripts\\verify_crm_writeback.py

本物の DB と、本物の HTTP でつながるモック CRM を使う。司令塔（LLM を呼ぶ部分）だけを代役に差し替える。
モック CRM はこのスクリプトが別プロセスで起動する（空いているポート・その場で作る使い捨てのキー・一時ファイル）。
手元で動かしているモック CRM（8090 番）とその記録には触れない。

確かめること（docs/書き戻し_設計メモ.md 2章）:
  承認      画面と同じ入口で承認 → CRM に1件、書き戻しの記録が送信済み、送信内容（原文）は DB から消える
  送らない   初回の差し戻し、問合せ番号が不明（0）の承認
  二重      同じ承認の二重押し・再分析の承認でも CRM は問合せにつき1件。応答だけ失われたあとの再送でも増えない
  訂正      承認→差し戻しで CRM の記録が取り消しになる
  障害      CRM が 503・停止・キー違いのとき、判定は 200 で記録済み、書き戻しは失敗で残り、再送で届く
  突き合わせ 不一致 0 件。未送信があるときは「1 承認が有効なのに CRM に無い」として出る
  権限・制約 書き戻しの記録は削除できない。送信済みなのに送信内容が残る行を DB が拒否する。監査ログは追記のみのまま

確認用に入れた行（analysis_id が verify- で始まる）は、最後に所有者ロールで消す。1つでも期待と違えば終了コード 1。
"""

import asyncio
import os
import secrets
import socket

# 次の行の nosec：モックの相手役を別プロセスで起動するために使う。引数は固定で、外から来る値を含まない
import subprocess  # nosec B404
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.crm_writeback import MISMATCH_MISSING, reconcile  # noqa: E402
from app.main import app  # noqa: E402
from app.routers.analysis import get_crm_client, get_orchestrator  # noqa: E402
from app.services.crm_client import CrmClient  # noqa: E402
from app.services.db_store import DbStore, sqlstate_of  # noqa: E402
from scripts.migrate_json_to_db import _connect_owner  # noqa: E402
from scripts.resend_crm_writebacks import resend_all  # noqa: E402

PERMISSION_DENIED = "42501"
CHECK_VIOLATION = "23514"
TEXT = "お問い合わせありがとうございます。確認用の回答案です（架空）。"


class _Orchestrator:
    """司令塔の代役。LLM を呼ばず、次に使う analysis_id で決まった結果を返す"""

    next_id = ""

    async def run_autonomous_analysis(self, **kwargs):
        return {
            "orchestration_id": self.next_id,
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


class _Rollback(Exception):
    """確認用の SQL を確定させないための合図"""


def _sqlstate_when(store: DbStore, sql: str, params: tuple = ()) -> str:
    """アプリ用ロールで SQL を1本実行し、拒否されたときのエラーコードを返す（通ったら 'OK'。通っても確定させない）"""
    try:
        with store._cursor() as cur:
            cur.execute(sql, params)
            raise _Rollback()
    except _Rollback:
        return "OK"
    except Exception as e:  # ここでは「どのコードで拒否されたか」を見るのが目的。内容は結果表に出す
        return sqlstate_of(e) or type(e).__name__


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_mock_crm(port: int, api_key: str, data_file: Path) -> subprocess.Popen:
    env = {**os.environ, "CRM_WRITEBACK_API_KEY": api_key, "MOCK_CRM_DATA_FILE": str(data_file)}
    # 次の行の nosec：実行するのはこのスクリプトを動かしている Python と固定の引数だけ
    proc = subprocess.Popen(  # nosec B603
        [sys.executable, "-m", "uvicorn", "scripts.mock_crm:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return proc
        except httpx.HTTPError:
            time.sleep(0.3)
    proc.kill()
    raise SystemExit("モック CRM を起動できませんでした")


def main() -> None:
    store = DbStore()
    run = uuid.uuid4().hex[:8]
    base = (
        8_000_000_000_000 + (int(run, 16) % 1_000_000_000) * 100
    )  # 確認用の問合せ番号。手元の番号と重ならない大きな値
    api_key = secrets.token_hex(16)
    port = _free_port()
    crm_url = f"http://127.0.0.1:{port}"
    rows: list[tuple[str, str, str, bool]] = []  # (区分, 確認, 実際, 合否)

    def check(group: str, name: str, actual: object, expected: object) -> None:
        rows.append((group, name, str(actual), actual == expected))

    tmp = tempfile.TemporaryDirectory()
    mock = _start_mock_crm(port, api_key, Path(tmp.name) / "mock_crm.json")
    crm_http = httpx.Client(base_url=crm_url, headers={"X-API-Key": api_key}, timeout=5)
    orchestrator = _Orchestrator()
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    app.dependency_overrides[get_crm_client] = lambda: CrmClient(base_url=crm_url, api_key=api_key, timeout=3)
    client = TestClient(app)
    counter = iter(range(1, 1000))

    def analyze(ticket_id: int) -> str:
        """画面の「分析する」に当たる。会話ログを1件作り、analysis_id を返す"""
        orchestrator.next_id = f"verify-{run}-{next(counter)}"
        res = client.post(
            "/v1/analysis",
            json={"ticket_id": ticket_id, "analysis_types": ["classification"], "ticket_content": "確認用（架空）"},
        )
        assert res.status_code == 200, res.text
        return res.json()["job_id"]

    def approve(analysis_id: str, text: str = TEXT) -> dict:
        res = client.post(
            f"/v1/analysis/{analysis_id}/decision",
            json={"decision": "approved", "category": "how_to", "urgency": "medium", "response_text": text},
        )
        return {"http": res.status_code, **res.json()}

    def reject(analysis_id: str) -> dict:
        res = client.post(f"/v1/analysis/{analysis_id}/decision", json={"decision": "rejected", "reason": "確認用"})
        return {"http": res.status_code, **res.json()}

    def crm_record(ticket_id: int) -> dict | None:
        res = crm_http.get(f"/crm/tickets/{ticket_id}")
        return res.json() if res.status_code == 200 else None

    def crm_count() -> int:
        return len(crm_http.get("/crm/tickets").json()["records"])

    def writebacks(analysis_id: str) -> list[dict]:
        return [w for w in store.list_writebacks() if w["analysis_id"] == analysis_id]

    def mismatches() -> list[str]:
        """この確認で使った問合せ番号だけを突き合わせる（手元の他の記録は別のモック CRM にあるため対象外）"""
        decisions = [d for d in store.list_decisions_with_ticket() if d["analysis_id"].startswith(f"verify-{run}-")]
        wbs = [w for w in store.list_writebacks() if w["analysis_id"].startswith(f"verify-{run}-")]
        return [
            m["kind"] for m in reconcile(decisions, wbs, crm_http.get("/crm/tickets").json()["records"])["mismatches"]
        ]

    try:
        # ---- 承認 → CRM に1件 ----
        t1 = base + 1
        a1 = analyze(t1)
        res = approve(a1)
        check("承認", "承認は 200 で、書き戻しが送信済み", (res["http"], res["writeback_status"]), (200, "sent"))
        check("承認", "応答に CRM 側の記録の ID が入る", res["crm_record_id"], f"CRM-{t1}")
        rec = crm_record(t1) or {}
        check(
            "承認",
            "CRM に分類・緊急度・回答案の原文が届く",
            (rec.get("category"), rec.get("urgency"), rec.get("response_text")),
            ("how_to", "medium", TEXT),
        )
        check("承認", "CRM の記録が analysis_id で監査ログとつながる", rec.get("analysis_id"), a1)
        wb = writebacks(a1)
        check(
            "承認", "書き戻しの記録が1件・送信済み・試行1回", [(w["status"], w["attempts"]) for w in wb], [("sent", 1)]
        )
        check("承認", "送信済みの行は送信内容（原文）を持たない", [w["has_payload"] for w in wb], [False])
        history = store.ticket_history(t1)
        check(
            "承認",
            "問合せ番号の履歴に分析・判定・書き戻しが並ぶ",
            [h["kind"] for h in history],
            ["分析", "判定", "書き戻し"],
        )

        # ---- 送らないもの ----
        t2 = base + 2
        a2 = analyze(t2)
        res = reject(a2)
        check(
            "送らない", "初回の差し戻しは書き戻しなし", (res["http"], res["writeback_status"]), (200, "not_applicable")
        )
        check(
            "送らない", "初回の差し戻しでは CRM にも記録にも何も増えない", (crm_record(t2), writebacks(a2)), (None, [])
        )
        a0 = analyze(0)
        res = approve(a0)
        check(
            "送らない",
            "問合せ番号が不明（0）の承認は書き戻しなし",
            (res["http"], res["writeback_status"]),
            (200, "not_applicable"),
        )
        check(
            "送らない",
            "不明の承認も監査ログには残る",
            len([d for d in store.list_decisions_with_ticket() if d["analysis_id"] == a0]),
            1,
        )

        # ---- 二重に送らない ----
        res = approve(a1)
        rec = crm_record(t1) or {}
        check(
            "二重",
            "同じ承認の二重押しでも CRM は問合せにつき1件（版が上がるだけ）",
            (res["writeback_status"], rec.get("revision"), crm_count()),
            ("sent", 2, 1),
        )
        a1b = analyze(t1)
        res = approve(a1b, "再分析後の回答（架空）")
        rec = crm_record(t1) or {}
        check(
            "二重",
            "再分析の承認は同じ1件を上書きする",
            (rec.get("analysis_id"), rec.get("response_text"), crm_count()),
            (a1b, "再分析後の回答（架空）", 1),
        )

        # ---- 訂正（承認 → 差し戻し） ----
        res = reject(a1b)
        rec = crm_record(t1) or {}
        check("訂正", "承認→差し戻しで取り消しが送られる", (res["http"], res["writeback_status"]), (200, "sent"))
        check(
            "訂正",
            "CRM の記録は消えず、状態が取り消しになる",
            (rec.get("status"), rec.get("response_text")),
            ("withdrawn", "再分析後の回答（架空）"),
        )
        check("訂正", "ここまでで突き合わせの不一致は 0 件", mismatches(), [])

        # ---- 障害：一時的な 503 ----
        t3 = base + 3
        a3 = analyze(t3)
        crm_http.post("/crm/_control", json={"fail_next": 1})
        res = approve(a3)
        check(
            "障害",
            "CRM が 503 でも判定は 200 で記録済み、書き戻しは失敗",
            (res["http"], res["writeback_status"], res["decision"]),
            (200, "failed", "approved"),
        )
        wb = writebacks(a3)
        check(
            "障害",
            "失敗の行は送信内容を持ったまま残る（再送用）",
            [(w["status"], w["has_payload"], w["attempts"]) for w in wb],
            [("failed", True, 1)],
        )
        check("障害", "未送信の間、突き合わせは「CRM に無い」を1件出す", mismatches(), [MISMATCH_MISSING])

        # ---- 障害：応答だけ失われる（CRM には届いている） ----
        t4 = base + 4
        a4 = analyze(t4)
        crm_http.post("/crm/_control", json={"lose_response_next": 1})
        res = approve(a4)
        check("障害", "応答だけ失われた場合も、こちらの記録は失敗になる", res["writeback_status"], "failed")
        check("障害", "そのとき CRM には届いている（版 1）", (crm_record(t4) or {}).get("revision"), 1)

        # ---- 障害：CRM が止まっている・キーが違う ----
        t5, t6 = base + 5, base + 6
        a5, a6 = analyze(t5), analyze(t6)
        app.dependency_overrides[get_crm_client] = lambda: CrmClient(
            base_url=f"http://127.0.0.1:{_free_port()}", api_key=api_key, timeout=3
        )
        res = approve(a5)
        check(
            "障害",
            "CRM が止まっていても判定は 200 で記録済み、書き戻しは失敗",
            (res["http"], res["writeback_status"]),
            (200, "failed"),
        )
        app.dependency_overrides[get_crm_client] = lambda: CrmClient(base_url=crm_url, api_key="wrong-key", timeout=3)
        res = approve(a6)
        check(
            "障害",
            "API キーが違う（401）ときも判定は 200、書き戻しは失敗",
            (res["http"], res["writeback_status"]),
            (200, "failed"),
        )
        app.dependency_overrides[get_crm_client] = lambda: CrmClient(base_url=crm_url, api_key=api_key, timeout=3)

        # ---- 再送 ----
        mine = lambda r: r["analysis_id"].startswith(f"verify-{run}-")  # noqa: E731
        resend = lambda: asyncio.run(  # noqa: E731  確認用の行だけを送る（手元の未送信分には触れない）
            resend_all(store, CrmClient(base_url=crm_url, api_key=api_key, timeout=3), only=mine)
        )
        resent = resend()
        check(
            "再送",
            "失敗の4件がすべて送信済みになる",
            sorted((r["ticket_id"], r["after"]) for r in resent),
            [(t, "sent") for t in (t3, t4, t5, t6)],
        )
        check(
            "再送", "応答だけ失われた分は再送しても増えない（版 1 のまま）", (crm_record(t4) or {}).get("revision"), 1
        )
        check(
            "再送",
            "再送後は送信内容が DB から消える",
            [w["has_payload"] for a in (a3, a4, a5, a6) for w in writebacks(a)],
            [False] * 4,
        )
        check("再送", "再送後の突き合わせは不一致 0 件", mismatches(), [])
        check("再送", "もう一度流しても送るものが無い", resend(), [])

        # ---- 置き換え：未送信の古い承認を、新しい承認が追い越す ----
        t7 = base + 7
        a7, a7b = analyze(t7), analyze(t7)
        crm_http.post("/crm/_control", json={"fail_next": 1})
        approve(a7, "古い承認（架空）")
        approve(a7b, "新しい承認（架空）")
        check(
            "置き換え",
            "未送信だった古い承認は置き換え済みになり、送信内容も消える",
            [(w["status"], w["has_payload"]) for w in writebacks(a7)],
            [("superseded", False)],
        )
        resend()
        check(
            "置き換え",
            "再送しても CRM は新しい承認のまま",
            (crm_record(t7) or {}).get("response_text"),
            "新しい承認（架空）",
        )

        # ---- 権限・制約（アプリ用ロール） ----
        wb_id = writebacks(a1)[0]["id"]
        check(
            "権限",
            "書き戻しの記録の削除は拒否される",
            _sqlstate_when(store, "DELETE FROM crm_writebacks WHERE id = %s", (wb_id,)),
            PERMISSION_DENIED,
        )
        check(
            "権限",
            "監査ログの更新は拒否されるまま",
            _sqlstate_when(store, "UPDATE audit_decisions SET reason = 'x' WHERE analysis_id = %s", (a1,)),
            PERMISSION_DENIED,
        )
        check(
            "権限",
            "監査ログの削除は拒否されるまま",
            _sqlstate_when(store, "DELETE FROM audit_decisions WHERE analysis_id = %s", (a1,)),
            PERMISSION_DENIED,
        )
        check(
            "制約",
            "送信済みの行に送信内容を戻す更新は CHECK 違反",
            _sqlstate_when(store, "UPDATE crm_writebacks SET payload = '{}'::jsonb WHERE id = %s", (wb_id,)),
            CHECK_VIOLATION,
        )
        check(
            "制約",
            "状態が4つ以外は CHECK 違反",
            _sqlstate_when(store, "UPDATE crm_writebacks SET status = 'done' WHERE id = %s", (wb_id,)),
            CHECK_VIOLATION,
        )
        check(
            "制約",
            "会話ログの問合せ番号に負の値は入らない",
            _sqlstate_when(
                store,
                "INSERT INTO conversation_logs (analysis_id, ticket_title, ticket_content, result, ticket_id) VALUES (%s, '', '', '{}'::jsonb, -1)",
                (f"verify-{run}-neg",),
            ),
            CHECK_VIOLATION,
        )
    finally:
        app.dependency_overrides.clear()
        crm_http.close()
        mock.terminate()
        try:
            mock.wait(timeout=10)
        except subprocess.TimeoutExpired:
            mock.kill()
        tmp.cleanup()
        # 後始末（所有者ロール。確認用の行だけ消す。外部キーの向きに合わせて書き戻し → 監査ログ → 会話ログの順）
        conn = _connect_owner()
        try:
            cur = conn.cursor()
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
