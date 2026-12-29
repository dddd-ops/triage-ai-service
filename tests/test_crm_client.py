"""第3期-3（2026-12-26・No.81）: CRM への送信係（app/services/crm_client.py）の単体テスト。

本物の通信はしない。httpx の代役（MockTransport）で CRM の応答を作り、次を確かめる（設計メモ 2章 (d)(e)）。

- 登録は PUT、取り消しは POST。API キーと冪等キーをヘッダで送る
- 成功・二重に届いたとき（replayed）・503・401・時間切れ・接続拒否の扱い。失敗しても例外を上げない
- 接続先のキーが未設定なら、通信を試みない
- 取り消しの相手が CRM に無い（404）ときは成功として扱う
- deliver() が結果を書き戻しの記録に残す。失敗の文面に回答案の原文が入らない
"""

import asyncio
import json

import httpx

from app.services.crm_client import CrmClient, deliver
from tests.fakes import FakeStore

SECRET_TEXT = "ご連絡ありがとうございます。返金の手続きを進めます。"
UPSERT = {
    "id": 1,
    "ticket_id": 1001,
    "action": "upsert",
    "idempotency_key": "orch-1:7",
    "payload": {
        "ticket_id": 1001,
        "analysis_id": "orch-1",
        "category": "billing",
        "urgency": "high",
        "response_text": SECRET_TEXT,
        "approved_at": "2026-12-26T01:00:00+00:00",
    },
}
WITHDRAW = {
    "id": 2,
    "ticket_id": 1001,
    "action": "withdraw",
    "idempotency_key": "orch-1:8",
    "payload": {"ticket_id": 1001, "analysis_id": "orch-1", "withdrawn_at": "2026-12-26T02:00:00+00:00"},
}


def _client(handler, api_key: str = "test-key") -> CrmClient:
    return CrmClient(base_url="http://crm.test", api_key=api_key, timeout=1, transport=httpx.MockTransport(handler))


def _send(handler, writeback: dict, api_key: str = "test-key"):
    return asyncio.run(_client(handler, api_key).send(writeback))


def test_upsert_is_a_put_with_api_key_and_idempotency_key():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"], seen["path"] = request.method, request.url.path
        seen["api_key"] = request.headers["X-API-Key"]
        seen["idem"] = request.headers["Idempotency-Key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"crm_record_id": "CRM-1001", "revision": 1, "replayed": False})

    result = _send(handler, UPSERT)
    assert result.ok and result.crm_record_id == "CRM-1001" and result.replayed is False
    assert seen == {
        "method": "PUT",
        "path": "/crm/tickets/1001",
        "api_key": "test-key",
        "idem": "orch-1:7",
        "body": UPSERT["payload"],
    }


def test_replayed_response_is_success():
    """応答だけ失われたあとの再送。CRM は処理済みと答える。成功として扱う"""

    def handler(request):
        return httpx.Response(200, json={"crm_record_id": "CRM-1001", "revision": 1, "replayed": True})

    result = _send(handler, UPSERT)
    assert result.ok and result.replayed is True


def test_withdraw_is_a_post_to_the_withdraw_path():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"], seen["path"] = request.method, request.url.path
        return httpx.Response(200, json={"crm_record_id": "CRM-1001", "revision": 2, "replayed": False})

    assert _send(handler, WITHDRAW).ok
    assert seen == {"method": "POST", "path": "/crm/tickets/1001/withdraw"}


def test_withdraw_of_a_missing_record_counts_as_done():
    result = _send(lambda request: httpx.Response(404, json={"detail": "なし"}), WITHDRAW)
    assert result.ok and result.crm_record_id == ""


def test_upsert_404_is_a_failure():
    assert _send(lambda request: httpx.Response(404, json={}), UPSERT).ok is False


def test_server_error_and_auth_error_are_failures_without_exception():
    for status in (503, 401, 500):
        result = _send(lambda request, s=status: httpx.Response(s, json={"detail": SECRET_TEXT}), UPSERT)
        assert result.ok is False
        assert str(status) in result.error
        assert SECRET_TEXT not in result.error  # CRM の応答文も、原文も、失敗の理由に写さない


def test_timeout_and_connection_error_are_failures_without_exception():
    def timeout(request):
        raise httpx.ReadTimeout("timeout", request=request)

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    assert "秒以内" in _send(timeout, UPSERT).error
    result = _send(refused, UPSERT)
    assert result.ok is False and "ConnectError" in result.error


def test_unexpected_response_body_is_a_failure():
    assert _send(lambda request: httpx.Response(200, json={"unexpected": True}), UPSERT).ok is False


def test_missing_api_key_does_not_try_to_connect():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={"crm_record_id": "x"})

    result = _send(handler, UPSERT, api_key="")
    assert result.ok is False and "未設定" in result.error
    assert calls == []


def _store_with_pending(writeback: dict) -> FakeStore:
    store = FakeStore()
    store.writebacks.append({**writeback, "status": "pending", "attempts": 0, "last_error": "", "crm_record_id": ""})
    return store


def test_deliver_marks_sent_and_clears_the_payload():
    store = _store_with_pending(UPSERT)
    client = _client(lambda request: httpx.Response(201, json={"crm_record_id": "CRM-1001", "revision": 1}))
    result = asyncio.run(deliver(UPSERT, client, store))
    assert result.ok
    row = store.writebacks[0]
    assert (row["status"], row["crm_record_id"], row["attempts"], row["payload"]) == ("sent", "CRM-1001", 1, None)


def test_deliver_marks_failed_and_keeps_the_payload_for_resend():
    store = _store_with_pending(UPSERT)
    client = _client(lambda request: httpx.Response(503, json={}))
    result = asyncio.run(deliver(UPSERT, client, store))
    assert result.ok is False
    row = store.writebacks[0]
    assert (row["status"], row["attempts"]) == ("failed", 1)
    assert row["payload"]["response_text"] == SECRET_TEXT
    assert SECRET_TEXT not in row["last_error"]


def test_list_records_returns_the_crm_side_records():
    client = _client(lambda request: httpx.Response(200, json={"records": [{"ticket_id": 1001}]}))
    assert asyncio.run(client.list_records()) == [{"ticket_id": 1001}]
