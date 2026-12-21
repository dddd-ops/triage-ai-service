"""第3期-1（2026-12-13・No.79）: 画面の配信と、承認／差し戻しの監査ログの単体テスト。LLM は呼ばない。

2026-12-16 第3期-2（No.80）: 監査ログの書き先が jsonl から DB（audit_decisions 表）に変わった。
tests/ では保存係をメモリ上の代役（FakeStore）に差し替える。確かめる内容は次のとおり。

- GET /ui が HTML を返す
- POST /v1/analysis/{id}/decision が1件記録し、項目（日時・相関ID・判定・理由・2つのハッシュ・編集有無）が揃う
- 差し戻しに理由が無ければ 422 で、記録が増えない
- ハッシュは表示していた分類・回答案の SHA-256 で、原文は監査ログに残らない
- 会話ログに無い analysis_id は 404（設計メモ 4章）。保存係に接続できなければ 503
- 応答の audit_log_path は項目を残し、値は書き先の表示（db:audit_decisions）
"""

import hashlib

import pytest
from fastapi.testclient import TestClient

from app.core import audit_log
from app.main import app
from app.routers.analysis import get_store
from app.services.db_store import StoreUnavailableError
from tests.fakes import FakeStore


@pytest.fixture
def store():
    s = FakeStore()
    # 判定の前に分析が済んでいる状態（会話ログが1件ある）を作る
    s.insert_conversation("orch-123", "件名", "本文", {"classification": {"category": "billing"}})
    s.insert_conversation("orch-1", "件名", "本文", {})
    return s


@pytest.fixture
def client(store):
    app.dependency_overrides[get_store] = lambda: store
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_ui_page_is_served(client):
    res = client.get("/ui")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert "問合せトリアージAI" in res.text
    assert "/v1/analysis" in res.text  # 画面の JS が API を呼ぶ


def test_approve_records_one_decision(client, store):
    res = client.post(
        "/v1/analysis/orch-123/decision",
        json={
            "decision": "approved",
            "category": "billing",
            "response_text": "ご連絡ありがとうございます。",
            "edited": True,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["analysis_id"] == "orch-123"
    assert body["decision"] == "approved"
    assert body["audit_log_path"] == "db:audit_decisions"  # 項目は残す（既存 API の互換）
    assert len(store.decisions) == 1
    row = store.decisions[0]
    assert set(row) == {"recorded_at", "analysis_id", "decision", "reason", "category_hash", "response_hash", "edited"}
    assert row["analysis_id"] == "orch-123"
    assert row["decision"] == "approved"
    assert row["edited"] is True
    assert row["category_hash"] == hashlib.sha256(b"billing").hexdigest()
    assert row["response_hash"] == hashlib.sha256("ご連絡ありがとうございます。".encode()).hexdigest()
    assert row["recorded_at"] == body["recorded_at"]
    # 原文は監査ログに残らない
    assert "ご連絡ありがとうございます" not in str(row)


def test_reject_requires_reason(client, store):
    res = client.post("/v1/analysis/orch-1/decision", json={"decision": "rejected", "reason": "   "})
    assert res.status_code == 422
    assert store.decisions == []

    res = client.post("/v1/analysis/orch-1/decision", json={"decision": "rejected", "reason": "分類が誤り"})
    assert res.status_code == 200
    assert store.decisions[0]["decision"] == "rejected"
    assert store.decisions[0]["reason"] == "分類が誤り"
    assert store.decisions[0]["edited"] is False


def test_invalid_decision_value_is_rejected(client):
    res = client.post("/v1/analysis/orch-1/decision", json={"decision": "maybe"})
    assert res.status_code == 422


def test_unknown_analysis_id_is_404(client, store):
    """会話ログに無い ID への判定は記録しない（相手のいない承認記録を作らない）"""
    res = client.post("/v1/analysis/no-such-id/decision", json={"decision": "approved"})
    assert res.status_code == 404
    assert store.decisions == []


def test_decision_returns_503_when_store_is_down(client, store, monkeypatch):
    def down(record):
        raise StoreUnavailableError("接続できません")

    monkeypatch.setattr(store, "insert_decision", down)
    res = client.post("/v1/analysis/orch-1/decision", json={"decision": "approved"})
    assert res.status_code == 503


def test_double_press_keeps_every_decision(client, store):
    """同じ ID への判定は弾かずに全件残す（承認→差し戻しの訂正を記録できるように。設計メモ 3章 ⑥）"""
    client.post("/v1/analysis/orch-1/decision", json={"decision": "approved"})
    client.post("/v1/analysis/orch-1/decision", json={"decision": "rejected", "reason": "見直し"})
    assert [d["decision"] for d in store.decisions] == ["approved", "rejected"]


def test_append_decision_writes_to_store_and_names_destination(store):
    rec = audit_log.build_decision_record("orch-1", "approved", "", "bug", "x", False)
    assert audit_log.append_decision(rec, store) == "db:audit_decisions"
    assert store.decisions == [rec]
