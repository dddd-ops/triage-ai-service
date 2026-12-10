"""回答案評価の根拠照合。LLM を呼ばない経路（tone_check を無効化）で確認する。"""

import asyncio
from datetime import datetime

from app.agents.quality_evaluator_agent import QualityEvaluatorAgent
from app.core.quality_config import QUALITY_THRESHOLDS
from app.models.agent_schemas import QualityCriteria, TaskResult

SRC = [
    {
        "id": "KB-010",
        "kind": "article",
        "title": "サポート窓口の案内",
        "similarity": 0.8,
        "text": "サポート窓口の案内\n電話: 0120-456-789（受付 9:00〜18:00）",
    }
]


def _eval(result: dict, ticket_content="電話番号を教えてください"):
    tr = TaskResult(
        task_id="t",
        success=True,
        result=result,
        execution_time_ms=1,
        timestamp=datetime.utcnow(),
        metadata={"task_type": "response_generation", "ticket_content": ticket_content},
    )
    agent = QualityEvaluatorAgent(openai_service=None)
    return asyncio.run(agent.evaluate_result(tr, QualityCriteria(), "response_generation"))


def _long(text):
    return text + "　" * (110 - len(text))


def test_根拠のない電話番号は致命かつ修正可能(monkeypatch):
    monkeypatch.setitem(QUALITY_THRESHOLDS["response_generation"], "tone_check", False)
    ev = _eval({"response": _long("窓口は 012-3456-7890 です。"), "steps": ["お電話ください"], "sources": []})
    assert ev.verdict == "ok_with_notes"
    assert any(i.message.startswith("根拠のない具体情報") and i.fixable for i in ev.critical_issues)
    assert ev.retryable is True


def test_根拠にある電話番号は指摘しない(monkeypatch):
    monkeypatch.setitem(QUALITY_THRESHOLDS["response_generation"], "tone_check", False)
    ev = _eval(
        {
            "response": _long("窓口は 0120-456-789 です [KB-010]。"),
            "steps": ["9:00〜18:00にお電話ください"],
            "sources": SRC,
        }
    )
    assert not any(i.message.startswith("根拠のない具体情報") for i in ev.critical_issues)


def test_手順の中の未根拠URLも拾う(monkeypatch):
    monkeypatch.setitem(QUALITY_THRESHOLDS["response_generation"], "tone_check", False)
    ev = _eval(
        {
            "response": _long("以下の手順をお試しください。"),
            "steps": ["https://example.com/reset を開く"],
            "sources": SRC,
        }
    )
    assert any("https://example.com/reset" in i.message for i in ev.critical_issues)


def test_次のアクションの中の未根拠URLも拾う(monkeypatch):
    """M6: next_actions も根拠照合の対象に含める（steps と同様の扱い）"""
    monkeypatch.setitem(QUALITY_THRESHOLDS["response_generation"], "tone_check", False)
    ev = _eval(
        {
            "response": _long("以下をご確認ください。"),
            "steps": [],
            "next_actions": ["https://example.com/reset を開く"],
            "sources": SRC,
        }
    )
    assert any("https://example.com/reset" in i.message for i in ev.critical_issues)
