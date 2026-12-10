"""評価エージェントが返す Evaluation の形の検証。
LLMを呼ばない経路（構造チェックのみで完結するケース）で確認する。"""

import asyncio
from datetime import datetime

from app.agents.quality_evaluator_agent import QualityEvaluatorAgent
from app.models.agent_schemas import QualityCriteria, TaskResult


def _task_result(result: dict) -> TaskResult:
    return TaskResult(
        task_id="t",
        success=True,
        result=result,
        execution_time_ms=1,
        timestamp=datetime.utcnow(),
        metadata={"task_type": "classification"},
    )


def _eval(result: dict):
    agent = QualityEvaluatorAgent(openai_service=None)  # 構造チェックのみの経路
    return asyncio.run(agent.evaluate_result(_task_result(result), QualityCriteria(), "classification"))


def test_無効カテゴリは致命かつ修正可能():
    ev = _eval({"category": "存在しない分類", "confidence": 0.9, "reasoning": "r"})
    assert ev.verdict == "ok_with_notes"
    assert any(i.severity == "critical" and i.fixable for i in ev.critical_issues)
    assert ev.retryable is True


def test_自信度低は軽微でokのまま():
    ev = _eval({"category": "tech_trouble", "confidence": 0.5, "reasoning": "r"})
    assert ev.verdict == "ok"
    assert ev.passed is True
    assert any("onfidence" in i.message for i in ev.minor_issues)


def test_scoreは廃止されNone():
    ev = _eval({"category": "tech_trouble", "confidence": 0.9, "reasoning": "r"})
    assert ev.score is None
