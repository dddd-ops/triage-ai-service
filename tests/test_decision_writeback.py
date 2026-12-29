"""第3期-3（2026-12-26・No.81）: 判定の入口（/decision）と書き戻しの単体テスト。LLM も DB も CRM も使わない。

保存係はメモリ上の代役（FakeStore）、CRM への通信は httpx の代役に差し替える。確かめる内容（設計メモ 2章）:

- 承認すると CRM に1件登録され、書き戻しの記録が送信済みになり、送信内容（原文）は記録から消える
- 初回の差し戻しは何も送らない。問合せ番号が不明（0）の承認も送らない。どちらも監査ログには残る
- CRM に届かなくても判定は 200 で記録済み。書き戻しは失敗（再送待ち）で、送信内容を持ったまま残る
- 同じ承認の二重押し・再分析の承認でも、CRM の記録は問合せにつき1件
- 承認を差し戻しに訂正すると、CRM に取り消しが届く
- /v1/analysis が問合せ番号を会話ログに残す
"""

import hashlib

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers.analysis import _ticket_number, get_crm_client, get_orchestrator, get_store
from app.services.crm_client import CrmClient
from app.services.db_store import StoreUnavailableError
from tests.fakes import FakeStore

TEXT = "ご連絡ありがとうございます。請求書を再発行します。"
APPROVE = {"decision": "approved", "category": "billing", "urgency": "high", "response_text": TEXT, "edited": True}
REJECT = {"decision": "rejected", "reason": "分類が誤り", "category": "billing", "response_text": TEXT}


class FakeCrm:
    """CRM の代役。届いた要求を覚え、問合せ番号につき1件の記録を持つ（scripts/mock_crm.py と同じ規則の最小版）"""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.records: dict[int, dict] = {}
        self.processed: set[str] = set()
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        ticket_id = int(request.url.path.split("/")[3])
        key = request.headers["Idempotency-Key"]
        if key in self.processed:
            return httpx.Response(200, json={"crm_record_id": f"CRM-{ticket_id}", "replayed": True})
        self.processed.add(key)
        if request.url.path.endswith("/withdraw"):
            if ticket_id not in self.records:
                return httpx.Response(404, json={})
            self.records[ticket_id]["status"] = "withdrawn"
            return httpx.Response(200, json={"crm_record_id": f"CRM-{ticket_id}", "replayed": False})
        import json

        created = ticket_id not in self.records
        self.records[ticket_id] = {**json.loads(request.content), "status": "active"}
        return httpx.Response(201 if created else 200, json={"crm_record_id": f"CRM-{ticket_id}", "replayed": False})


@pytest.fixture
def store():
    s = FakeStore()
    s.insert_conversation("orch-A", "件名", "本文", {}, ticket_id=1001)
    s.insert_conversation("orch-B", "件名", "本文（再分析）", {}, ticket_id=1001)
    s.insert_conversation("orch-C", "別件", "本文", {}, ticket_id=2002)
    s.insert_conversation("orch-old", "番号なし", "本文", {})  # 問合せ番号が不明（0）
    return s


@pytest.fixture
def crm():
    return FakeCrm()


@pytest.fixture
def client(store, crm):
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_crm_client] = lambda: CrmClient(
        base_url="http://crm.test", api_key="test-key", timeout=1, transport=httpx.MockTransport(crm.handler)
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def _decide(client, analysis_id: str, body: dict) -> dict:
    res = client.post(f"/v1/analysis/{analysis_id}/decision", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def test_approval_writes_one_record_to_crm(client, store, crm):
    body = _decide(client, "orch-A", APPROVE)
    assert body["writeback_status"] == "sent"
    assert body["crm_record_id"] == "CRM-1001"
    assert body["audit_log_path"] == "db:audit_decisions"  # 既存の項目はそのまま

    # CRM 側：問合せ番号 1001 に1件。分類・緊急度・編集後の回答案・承認日時が届いている
    assert list(crm.records) == [1001]
    record = crm.records[1001]
    assert record["analysis_id"] == "orch-A"
    assert (record["category"], record["urgency"], record["response_text"]) == ("billing", "high", TEXT)
    assert record["approved_at"] == body["recorded_at"]

    # こちら側：書き戻しの記録は送信済みで、原文を持っていない。監査ログと判定の番号でつながる
    assert len(store.writebacks) == 1
    wb = store.writebacks[0]
    assert (wb["status"], wb["action"], wb["attempts"], wb["payload"]) == ("sent", "upsert", 1, None)
    assert (wb["analysis_id"], wb["ticket_id"], wb["decision_id"]) == ("orch-A", 1001, 1)
    assert wb["idempotency_key"] == "orch-A:1"
    assert TEXT not in str(wb)
    # 監査ログは従来どおりハッシュだけ
    assert store.decisions[0]["response_hash"] == hashlib.sha256(TEXT.encode()).hexdigest()
    assert TEXT not in str(store.decisions[0])


def test_first_rejection_is_not_written_back(client, store, crm):
    body = _decide(client, "orch-A", REJECT)
    assert body["writeback_status"] == "not_applicable"
    assert "差し戻し" in body["writeback_note"]
    assert crm.requests == [] and store.writebacks == []
    assert [d["decision"] for d in store.decisions] == ["rejected"]  # 監査ログには残る


def test_approval_without_ticket_number_is_recorded_but_not_written_back(client, store, crm):
    body = _decide(client, "orch-old", APPROVE)
    assert body["writeback_status"] == "not_applicable"
    assert "問合せ番号" in body["writeback_note"]
    assert crm.requests == [] and store.writebacks == []
    assert len(store.decisions) == 1


def test_crm_down_keeps_the_decision_and_leaves_the_writeback_for_resend(client, store, crm):
    crm.down = True
    body = _decide(client, "orch-A", APPROVE)  # 200。判定は記録済み
    assert body["writeback_status"] == "failed"
    assert "再送待ち" in body["writeback_note"]
    assert body["crm_record_id"] == ""
    assert len(store.decisions) == 1 and crm.records == {}
    wb = store.writebacks[0]
    assert (wb["status"], wb["attempts"]) == ("failed", 1)
    assert wb["payload"]["response_text"] == TEXT  # 再送のために送信内容を持っている
    assert len(crm.requests) == 1  # 自動の再試行はしない


def test_double_press_of_approval_keeps_one_crm_record(client, store, crm):
    _decide(client, "orch-A", APPROVE)
    _decide(client, "orch-A", APPROVE)
    assert len(store.decisions) == 2  # 監査ログは全件残る（従来どおり）
    assert list(crm.records) == [1001]  # CRM は1件のまま
    assert [w["idempotency_key"] for w in store.writebacks] == ["orch-A:1", "orch-A:2"]


def test_approval_of_a_reanalysis_overwrites_the_same_crm_record(client, store, crm):
    _decide(client, "orch-A", APPROVE)
    _decide(client, "orch-B", {**APPROVE, "response_text": "再分析後の回答"})
    assert list(crm.records) == [1001]
    assert crm.records[1001]["analysis_id"] == "orch-B"
    assert crm.records[1001]["response_text"] == "再分析後の回答"


def test_correction_from_approved_to_rejected_withdraws_the_crm_record(client, store, crm):
    _decide(client, "orch-A", APPROVE)
    body = _decide(client, "orch-A", REJECT)
    assert body["writeback_status"] == "sent"
    assert "取り消し" in body["writeback_note"]
    assert crm.records[1001]["status"] == "withdrawn"
    assert [w["action"] for w in store.writebacks] == ["upsert", "withdraw"]
    # 2回目の差し戻しは何も送らない
    assert _decide(client, "orch-A", REJECT)["writeback_status"] == "not_applicable"
    assert len(crm.requests) == 2


def test_rejection_of_an_older_analysis_does_not_touch_the_crm_record(client, store, crm):
    """CRM がいま示しているのは再分析（orch-B）の承認。古い分析（orch-A）の差し戻しでは取り消さない"""
    _decide(client, "orch-A", APPROVE)
    _decide(client, "orch-B", APPROVE)
    assert _decide(client, "orch-A", REJECT)["writeback_status"] == "not_applicable"
    assert crm.records[1001]["status"] == "active" and crm.records[1001]["analysis_id"] == "orch-B"


def test_new_approval_supersedes_an_unsent_older_one(client, store, crm):
    """CRM 停止中の承認（未送信）のあとで承認し直すと、古い方は「置き換え済み」になり、あとから送られない"""
    crm.down = True
    _decide(client, "orch-A", APPROVE)
    crm.down = False
    _decide(client, "orch-B", APPROVE)
    assert [(w["analysis_id"], w["status"]) for w in store.writebacks] == [("orch-A", "superseded"), ("orch-B", "sent")]
    assert store.writebacks[0]["payload"] is None
    assert store.list_unsent_writebacks() == []


def test_tickets_do_not_affect_each_other(client, store, crm):
    crm.down = True
    _decide(client, "orch-A", APPROVE)
    crm.down = False
    _decide(client, "orch-C", APPROVE)
    assert [(w["ticket_id"], w["status"]) for w in store.writebacks] == [(1001, "failed"), (2002, "sent")]


def test_result_is_still_200_when_the_send_result_cannot_be_saved(client, store, crm, monkeypatch):
    """CRM には届いたが、その結果を DB に残せなかった場合。判定は記録済みなので 200。書き戻しは未送信のまま残る"""

    def down(writeback_id, crm_record_id):
        raise StoreUnavailableError("接続できません")

    monkeypatch.setattr(store, "mark_writeback_sent", down)
    body = _decide(client, "orch-A", APPROVE)
    assert body["writeback_status"] == "failed"
    assert store.writebacks[0]["status"] == "pending"
    assert len(store.list_unsent_writebacks()) == 1  # 再送で回収できる（CRM は同じ冪等キーを1回分として扱う）


def test_unknown_analysis_id_is_still_404_and_sends_nothing(client, store, crm):
    res = client.post("/v1/analysis/no-such-id/decision", json=APPROVE)
    assert res.status_code == 404
    assert crm.requests == [] and store.writebacks == []


# ---- /v1/analysis が問合せ番号を会話ログに残す ----


class _Orchestrator:
    async def run_autonomous_analysis(self, **kwargs):
        return {"orchestration_id": "orch-new", "status": "completed", "results": {}}


@pytest.mark.parametrize("sent, saved", [(1001, 1001), (0, 0), (-5, 0), (2**63, 0)])
def test_analysis_saves_the_ticket_number(client, store, sent, saved):
    app.dependency_overrides[get_orchestrator] = lambda: _Orchestrator()
    for path in ("/v1/analysis", "/v1/analysis/autonomous"):
        store.conversations.pop("orch-new", None)
        res = client.post(path, json={"ticket_id": sent, "analysis_types": ["classification"]})
        assert res.status_code == 200
        assert store.conversations["orch-new"]["ticket_id"] == saved


def test_ticket_number_rule():
    assert _ticket_number(1) == 1
    assert _ticket_number(2**63 - 1) == 2**63 - 1
    assert _ticket_number(0) == 0
    assert _ticket_number(-1) == 0
