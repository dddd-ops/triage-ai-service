"""回答案の手順（steps）必須の条件（No.65）。
案内だけで足りる問合せ（電話番号の案内など）でも「steps が無い」が致命×修正可能になり再試行が走っていた。
手順が必須なのは、分類が how_to（使い方）・tech_trouble（技術トラブル）のときだけ。
それ以外の分類と、分類が未実行のときは必須にしない。"""

import asyncio
from datetime import datetime

import pytest

from app.agents.quality_evaluator_agent import QualityEvaluatorAgent
from app.core.quality_config import QUALITY_THRESHOLDS
from app.models.agent_schemas import QualityCriteria, TaskResult


def _eval(result: dict, category):
    meta = {"task_type": "response_generation", "ticket_content": "教えてください"}
    if category is not None:
        meta["analysis_results"] = {"classification": {"category": category, "confidence": 0.9}}
    tr = TaskResult(
        task_id="t", success=True, result=result, execution_time_ms=1, timestamp=datetime.utcnow(), metadata=meta
    )
    return asyncio.run(
        QualityEvaluatorAgent(openai_service=None).evaluate_result(tr, QualityCriteria(), "response_generation")
    )


NO_STEPS = {
    "response": "サポート窓口の受付時間は平日9時から18時です。" * 5,
    "steps": [],
    "confidence": 0.9,
    "sources": [],
}


def _steps_issue(ev):
    return [i for i in ev.critical_issues if "steps" in i.message]


@pytest.mark.parametrize("category", ["how_to", "tech_trouble"])
def test_使い方と技術トラブルでは手順の欠落が致命かつ修正可能(category, monkeypatch):
    monkeypatch.setitem(QUALITY_THRESHOLDS["response_generation"], "tone_check", False)
    ev = _eval(NO_STEPS, category)
    assert ev.verdict == "ok_with_notes"
    assert _steps_issue(ev) and _steps_issue(ev)[0].fixable
    assert ev.retryable is True


@pytest.mark.parametrize("category", ["billing", "account_procedure", "feedback", "other"])
def test_案内だけで足りる分類では手順が無くても致命にしない(category, monkeypatch):
    monkeypatch.setitem(QUALITY_THRESHOLDS["response_generation"], "tone_check", False)
    ev = _eval(NO_STEPS, category)
    assert _steps_issue(ev) == []
    assert ev.verdict == "ok"


def test_分類が未実行なら手順を必須にしない(monkeypatch):
    monkeypatch.setitem(QUALITY_THRESHOLDS["response_generation"], "tone_check", False)
    ev = _eval(NO_STEPS, None)
    assert _steps_issue(ev) == []
    assert ev.verdict == "ok"


def test_手順必須の分類は設定に置く():
    assert QUALITY_THRESHOLDS["response_generation"]["steps_required_categories"] == ["how_to", "tech_trouble"]
