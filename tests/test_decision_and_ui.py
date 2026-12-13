"""第3期-1（2026-12-13・No.79）: 画面の配信と、承認／差し戻しの監査ログの単体テスト。LLM は呼ばない。

- GET /ui が HTML を返す
- POST /v1/analysis/{id}/decision が jsonl に1行追記し、項目（日時・相関ID・判定・理由・2つのハッシュ・編集有無）が揃う
- 差し戻しに理由が無ければ 422 で、ログに行が増えない
- ハッシュは表示していた分類・回答案の SHA-256 で、原文はログに残らない
"""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app.core import audit_log
from app.core.config import settings
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    # 監査ログの書き先をテスト用の一時フォルダに向ける（既定の logs/ を汚さない）
    monkeypatch.setattr(settings, "AUDIT_LOG_PATH", str(tmp_path / "audit_log.jsonl"))
    return TestClient(app)


def _lines(path):
    return [json.loads(x) for x in open(path, encoding="utf-8").read().splitlines() if x]


def test_ui_page_is_served(client):
    res = client.get("/ui")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert "問合せトリアージAI" in res.text
    assert "/v1/analysis" in res.text  # 画面の JS が API を呼ぶ


def test_approve_appends_one_audit_line(client, tmp_path):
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
    rows = _lines(tmp_path / "audit_log.jsonl")
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == {"recorded_at", "analysis_id", "decision", "reason", "category_hash", "response_hash", "edited"}
    assert row["analysis_id"] == "orch-123"
    assert row["decision"] == "approved"
    assert row["edited"] is True
    assert row["category_hash"] == hashlib.sha256(b"billing").hexdigest()
    assert row["response_hash"] == hashlib.sha256("ご連絡ありがとうございます。".encode()).hexdigest()
    assert row["recorded_at"] == body["recorded_at"]
    # 原文はログに残らない
    raw = open(tmp_path / "audit_log.jsonl", encoding="utf-8").read()
    assert "ご連絡ありがとうございます" not in raw


def test_reject_requires_reason(client, tmp_path):
    res = client.post("/v1/analysis/orch-1/decision", json={"decision": "rejected", "reason": "   "})
    assert res.status_code == 422
    assert not (tmp_path / "audit_log.jsonl").exists()

    res = client.post("/v1/analysis/orch-1/decision", json={"decision": "rejected", "reason": "分類が誤り"})
    assert res.status_code == 200
    rows = _lines(tmp_path / "audit_log.jsonl")
    assert rows[0]["decision"] == "rejected"
    assert rows[0]["reason"] == "分類が誤り"
    assert rows[0]["edited"] is False


def test_invalid_decision_value_is_rejected(client):
    res = client.post("/v1/analysis/orch-1/decision", json={"decision": "maybe"})
    assert res.status_code == 422


def test_append_decision_appends_not_overwrites(tmp_path):
    path = tmp_path / "sub" / "audit.jsonl"
    for i in range(3):
        rec = audit_log.build_decision_record(f"id-{i}", "approved", "", "bug", "x", False)
        audit_log.append_decision(rec, path)
    rows = _lines(path)
    assert [r["analysis_id"] for r in rows] == ["id-0", "id-1", "id-2"]
