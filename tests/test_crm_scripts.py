"""第3期-3（2026-12-26・No.81）: 再送と突き合わせのスクリプトのうち、DB を使わない部分の単体テスト。

- 再送は未送信・失敗の行だけを送り、結果を書き戻しの記録に残す。--dry-run は何も送らない
- only を渡すと、選んだ行だけを送る（確認スクリプトが手元の未送信分に触れないため）
- 結果の表（Markdown）の形
"""

import asyncio

import httpx

from app.core.crm_writeback import MISMATCH_MISSING
from app.services.crm_client import CrmClient
from scripts.reconcile_crm_writebacks import format_history, format_report
from scripts.resend_crm_writebacks import format_rows, resend_all
from tests.fakes import FakeStore


def _store() -> FakeStore:
    store = FakeStore()
    for i, (analysis_id, ticket_id, status) in enumerate(
        [("orch-A", 1001, "failed"), ("orch-B", 2002, "sent"), ("orch-C", 3003, "pending")], start=1
    ):
        store.writebacks.append(
            {
                "id": i,
                "decision_id": i,
                "analysis_id": analysis_id,
                "ticket_id": ticket_id,
                "action": "upsert",
                "idempotency_key": f"{analysis_id}:{i}",
                "payload": None if status == "sent" else {"ticket_id": ticket_id, "analysis_id": analysis_id},
                "status": status,
                "crm_record_id": "CRM-2002" if status == "sent" else "",
                "attempts": 1,
                "last_error": "",
            }
        )
    return store


def _crm(handler) -> CrmClient:
    return CrmClient(base_url="http://crm.test", api_key="k", timeout=1, transport=httpx.MockTransport(handler))


def test_resend_sends_only_unsent_rows_with_the_original_idempotency_key():
    store, keys = _store(), []

    def handler(request):
        keys.append(request.headers["Idempotency-Key"])
        replayed = request.url.path.endswith("/1001")
        return httpx.Response(200, json={"crm_record_id": "CRM-x", "replayed": replayed})

    rows = asyncio.run(resend_all(store, _crm(handler)))
    assert keys == ["orch-A:1", "orch-C:3"]  # 送信済みの orch-B は送らない
    assert [(r["ticket_id"], r["before"], r["after"]) for r in rows] == [
        (1001, "failed", "sent"),
        (3003, "pending", "sent"),
    ]
    assert "届いていた" in rows[0]["note"]  # CRM が処理済みと答えた行は、その旨を表に出す
    assert [w["status"] for w in store.writebacks] == ["sent", "sent", "sent"]
    assert all(w["payload"] is None for w in store.writebacks)


def test_resend_keeps_failed_rows_when_crm_is_still_down():
    store = _store()
    rows = asyncio.run(resend_all(store, _crm(lambda request: httpx.Response(503, json={}))))
    assert [r["after"] for r in rows] == ["failed", "failed"]
    assert store.writebacks[0]["attempts"] == 2 and store.writebacks[0]["payload"] is not None


def test_dry_run_sends_nothing():
    store, calls = _store(), []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"crm_record_id": "x"})

    rows = asyncio.run(resend_all(store, _crm(handler), dry_run=True))
    assert calls == [] and len(rows) == 2
    assert [w["status"] for w in store.writebacks] == ["failed", "sent", "pending"]


def test_only_limits_the_rows_to_send():
    store = _store()
    crm = _crm(lambda request: httpx.Response(200, json={"crm_record_id": "x"}))
    rows = asyncio.run(resend_all(store, crm, only=lambda wb: wb["analysis_id"] == "orch-C"))
    assert [r["analysis_id"] for r in rows] == ["orch-C"]
    assert [w["status"] for w in store.writebacks] == ["failed", "sent", "sent"]


def test_tables_are_markdown():
    rows = [
        {
            "id": 1,
            "ticket_id": 1001,
            "analysis_id": "orch-A",
            "action": "upsert",
            "before": "failed",
            "after": "sent",
            "note": "CRM-1001",
        }
    ]
    assert format_rows(rows).splitlines()[2] == "| 1 | 1001 | orch-A | upsert | failed | sent | CRM-1001 |"

    report = {
        "counts": {"判定（承認）": 2},
        "mismatches": [{"kind": MISMATCH_MISSING, "ticket_id": 1001, "detail": "x"}],
    }
    text = format_report(report)
    assert "| 判定（承認） | 2 |" in text and "| 不一致 | 1 |" in text
    assert f"| {MISMATCH_MISSING} | 1001 | x |" in text
    assert "不一致の区分" not in format_report({"counts": {}, "mismatches": []})

    assert "記録はありません" in format_history(1001, [])
    history = format_history(
        1001, [{"at": "2026-12-26T01:00:00Z", "kind": "分析", "analysis_id": "orch-A", "detail": "件名"}]
    )
    assert "| 2026-12-26T01:00:00Z | 分析 | orch-A | 件名 |" in history
