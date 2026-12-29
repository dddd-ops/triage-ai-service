"""第3期-3（2026-12-26・No.81）: モックの CRM API（scripts/mock_crm.py）の単体テスト。

モックは確認の土台なので、モック自身が約束どおり動くことを先に確かめる（設計メモ 2章 (a)）。
記録の置き場は一時フォルダの JSON ファイル。ネットワークも DB も使わない。

- API キーが違えば 401。キーが未設定のモックは何も通さない
- 記録は問合せ番号につき1件。再度の登録は上書きで版が上がる
- 同じ冪等キーの再送は、何も変えずに前回の応答を返す
- 取り消しは記録を消さず状態を変える。記録が無ければ 404
- 障害の再現（503／保存したのに 503）。記録はプロセスを作り直しても残る
"""

import pytest
from fastapi.testclient import TestClient

from scripts.mock_crm import create_app

KEY = {"X-API-Key": "test-key"}


def _body(ticket_id: int = 1001, analysis_id: str = "orch-1", text: str = "回答") -> dict:
    return {
        "ticket_id": ticket_id,
        "analysis_id": analysis_id,
        "category": "billing",
        "urgency": "high",
        "response_text": text,
        "approved_at": "2026-12-26T01:00:00+00:00",
    }


def _put(client, key: str, body: dict):
    return client.put(f"/crm/tickets/{body['ticket_id']}", json=body, headers={**KEY, "Idempotency-Key": key})


def _withdraw(client, key: str, ticket_id: int = 1001):
    return client.post(
        f"/crm/tickets/{ticket_id}/withdraw",
        json={"ticket_id": ticket_id, "analysis_id": "orch-1", "withdrawn_at": "2026-12-26T02:00:00+00:00"},
        headers={**KEY, "Idempotency-Key": key},
    )


@pytest.fixture
def data_file(tmp_path):
    return tmp_path / "crm.json"


@pytest.fixture
def client(data_file):
    return TestClient(create_app(data_file=data_file, api_key="test-key"))


def test_wrong_or_missing_api_key_is_401(client):
    assert client.get("/crm/tickets").status_code == 401
    assert client.get("/crm/tickets", headers={"X-API-Key": "wrong"}).status_code == 401
    res = client.put("/crm/tickets/1001", json=_body(), headers={"X-API-Key": "wrong", "Idempotency-Key": "k"})
    assert res.status_code == 401
    assert client.get("/crm/tickets", headers=KEY).json() == {"records": []}


def test_mock_without_configured_key_rejects_everything(data_file):
    client = TestClient(create_app(data_file=data_file, api_key=""))
    assert client.get("/crm/tickets", headers={"X-API-Key": ""}).status_code == 401
    assert client.get("/health").status_code == 200  # 生存確認だけはキー不要


def test_first_upsert_creates_and_second_overwrites_the_same_ticket(client):
    res = _put(client, "orch-1:1", _body())
    assert res.status_code == 201
    assert res.json() == {"crm_record_id": "CRM-1001", "revision": 1, "replayed": False}

    res = _put(client, "orch-2:2", _body(analysis_id="orch-2", text="再分析の回答"))
    assert res.status_code == 200 and res.json()["revision"] == 2

    records = client.get("/crm/tickets", headers=KEY).json()["records"]
    assert len(records) == 1  # 問合せにつき1件
    assert records[0]["analysis_id"] == "orch-2"
    assert records[0]["response_text"] == "再分析の回答"
    assert records[0]["status"] == "active"


def test_same_idempotency_key_changes_nothing(client):
    _put(client, "orch-1:1", _body())
    res = _put(client, "orch-1:1", _body(text="同じキーで別の内容が来ても反映しない"))
    assert res.status_code == 200
    assert res.json() == {"crm_record_id": "CRM-1001", "revision": 1, "replayed": True}
    record = client.get("/crm/tickets/1001", headers=KEY).json()
    assert record["revision"] == 1 and record["response_text"] == "回答"


def test_missing_idempotency_key_is_400(client):
    assert client.put("/crm/tickets/1001", json=_body(), headers=KEY).status_code == 400


def test_ticket_id_in_path_and_body_must_match(client):
    res = client.put("/crm/tickets/2002", json=_body(1001), headers={**KEY, "Idempotency-Key": "k"})
    assert res.status_code == 422


def test_withdraw_keeps_the_record_and_changes_the_status(client):
    _put(client, "orch-1:1", _body())
    res = _withdraw(client, "orch-1:2")
    assert res.status_code == 200 and res.json()["revision"] == 2
    record = client.get("/crm/tickets/1001", headers=KEY).json()
    assert record["status"] == "withdrawn"
    assert record["withdrawn_at"] == "2026-12-26T02:00:00+00:00"
    assert record["response_text"] == "回答"  # 消さない

    # 取り消しのあとに承認し直すと、同じ1件が有効に戻る
    _put(client, "orch-1:3", _body(text="承認し直し"))
    assert client.get("/crm/tickets/1001", headers=KEY).json()["status"] == "active"


def test_withdraw_of_unknown_ticket_is_404(client):
    assert _withdraw(client, "orch-9:1", ticket_id=9999).status_code == 404
    assert client.get("/crm/tickets/9999", headers=KEY).status_code == 404


def test_fail_next_returns_503_without_saving(client):
    assert client.post("/crm/_control", json={"fail_next": 1}, headers=KEY).json()["fail_next"] == 1
    assert _put(client, "orch-1:1", _body()).status_code == 503
    assert client.get("/crm/tickets", headers=KEY).json()["records"] == []
    # 2回目（再送）は通る。届いていなかったので新規の 201
    assert _put(client, "orch-1:1", _body()).status_code == 201


def test_lose_response_saves_but_returns_503_and_resend_is_replayed(client):
    """「届いたのに失敗に見える」場合。同じ冪等キーで再送しても記録は増えず、版も上がらない"""
    client.post("/crm/_control", json={"lose_response_next": 1}, headers=KEY)
    assert _put(client, "orch-1:1", _body()).status_code == 503
    assert client.get("/crm/tickets/1001", headers=KEY).json()["revision"] == 1

    res = _put(client, "orch-1:1", _body())
    assert res.status_code == 200 and res.json()["replayed"] is True
    records = client.get("/crm/tickets", headers=KEY).json()["records"]
    assert len(records) == 1 and records[0]["revision"] == 1


def test_control_requires_api_key(client):
    assert client.post("/crm/_control", json={"fail_next": 1}).status_code == 401


def test_records_survive_a_restart(client, data_file):
    _put(client, "orch-1:1", _body())
    restarted = TestClient(create_app(data_file=data_file, api_key="test-key"))
    assert restarted.get("/crm/tickets/1001", headers=KEY).json()["analysis_id"] == "orch-1"
    # 冪等キーの記憶も残る
    assert _put(restarted, "orch-1:1", _body()).json()["replayed"] is True
