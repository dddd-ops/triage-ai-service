"""入口（routers/analysis.py）の単体テスト。LLM は呼ばず、司令塔を代役に差し替える。

2026-12-13 第3期-1（No.37・79）:
- 要求ボディの件名・本文・メールが司令塔へ渡ること（従来は "Sample content" に固定されていた）
- 未指定なら従来の固定値のままで、既存の呼び方の結果が変わらないこと
- 応答に quality（評価器の注記・再試行回数）が付き、既存項目（job_id・status・results）が残ること
"""

from fastapi.testclient import TestClient

from app.main import app
from app.routers.analysis import get_orchestrator


class _Orchestrator:
    """司令塔の代役。受け取った引数を記録し、固定の結果を返す"""

    def __init__(self):
        self.calls = []

    async def run_autonomous_analysis(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "orchestration_id": "orch-1",
            "ticket_id": kwargs["ticket_id"],
            "status": "completed",
            "results": {
                "classification": {
                    "success": True,
                    "result": {"category": "how_to", "confidence": 0.9, "flags": [], "reasoning": "r"},
                    "quality": {"verdict": "ok", "notes": [], "hints": []},
                    "retry_count": 0,
                },
                "response_generation": {
                    "success": True,
                    "result": {"response": "本文", "sources": []},
                    "quality": {"verdict": "ok_with_notes", "notes": ["根拠のない具体情報: 03-1234-5678"], "hints": []},
                    "retry_count": 1,
                },
            },
            "metadata": {},
        }


def _client():
    orch = _Orchestrator()
    app.dependency_overrides[get_orchestrator] = lambda: orch
    return TestClient(app), orch


def teardown_function():
    app.dependency_overrides.clear()


def test_body_fields_are_passed_to_orchestrator():
    client, orch = _client()
    res = client.post(
        "/v1/analysis",
        json={
            "ticket_id": 1,
            "analysis_types": ["classification"],
            "ticket_title": "ログインできない",
            "ticket_content": "今朝から全員ログインできません",
            "user_email": "a@example.com",
        },
    )
    assert res.status_code == 200
    call = orch.calls[0]
    assert call["ticket_title"] == "ログインできない"
    assert call["ticket_content"] == "今朝から全員ログインできません"
    assert call["user_email"] == "a@example.com"


def test_missing_body_fields_keep_legacy_defaults():
    client, orch = _client()
    res = client.post("/v1/analysis", json={"ticket_id": 1, "analysis_types": ["classification"]})
    assert res.status_code == 200
    call = orch.calls[0]
    assert call["ticket_title"] == "Sample Ticket"
    assert call["ticket_content"] == "Sample content"
    assert call["user_email"] == "user@example.com"


def test_response_keeps_existing_items_and_adds_quality():
    client, _ = _client()
    body = client.post(
        "/v1/analysis", json={"ticket_id": 1, "analysis_types": ["classification", "response_generation"]}
    ).json()
    assert body["job_id"] == "orch-1"
    assert body["status"] == "completed"
    assert body["results"]["classification"]["category"] == "how_to"
    q = body["quality"]
    assert q["classification"] == {"verdict": "ok", "notes": [], "hints": [], "retry_count": 0}
    assert q["response_generation"]["verdict"] == "ok_with_notes"
    assert q["response_generation"]["retry_count"] == 1
    assert "根拠のない具体情報" in q["response_generation"]["notes"][0]


def test_autonomous_endpoint_also_uses_body_fields():
    client, orch = _client()
    res = client.post(
        "/v1/analysis/autonomous",
        json={"ticket_id": 2, "analysis_types": ["classification"], "ticket_content": "本文です"},
    )
    assert res.status_code == 200
    assert orch.calls[0]["ticket_content"] == "本文です"
    assert orch.calls[0]["ticket_title"] == "Sample Ticket"
