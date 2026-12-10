"""感情分析結果の評価（No.75）。
ラベルとスコアの一貫性は規則（SENTIMENT_LABEL_RANGES の区間）で先に判定し、区間内なら LLM の採点に掛けない。
2026-11-25 の回帰で、採点モデルが gpt-4o-mini になった評価器が「neutral と 0.0 は不整合」という
致命注記を付けた（定義上 neutral は 0.0 付近が正しい）。"""

import asyncio
from datetime import datetime

from app.agents.quality_evaluator_agent import QualityEvaluatorAgent
from app.models.agent_schemas import QualityCriteria, TaskResult


class _LLMSaysInconsistent:
    """呼ばれたら必ず「不整合」と答える代役（2026-11-25 の誤検知の再現）。呼ばれた回数を記録する。
    例外で知らせる形にしないのは、評価器が例外を握って範囲チェックに落ちるため、呼ばれたことを見抜けないから"""

    def __init__(self):
        self.calls = 0

    async def evaluate_consistency(self, **kwargs):
        self.calls += 1
        return {"consistent": False, "reasoning": "neutral と 0.0 は不整合", "confidence": 0.9}


def _eval(result: dict, service):
    tr = TaskResult(
        task_id="t",
        success=True,
        result=result,
        execution_time_ms=1,
        timestamp=datetime.utcnow(),
        metadata={"task_type": "sentiment"},
    )
    agent = QualityEvaluatorAgent(openai_service=service)
    return asyncio.run(agent.evaluate_result(tr, QualityCriteria(), "sentiment"))


def test_neutralと0点0は規則で通りLLMに掛けない():
    llm = _LLMSaysInconsistent()
    ev = _eval({"overall_score": 0.0, "label": "neutral", "key_concerns": []}, llm)
    assert ev.verdict == "ok"
    assert ev.critical_issues == []
    assert llm.calls == 0


def test_LLMが不整合と言っても区間内なら致命にしない():
    llm = _LLMSaysInconsistent()
    ev = _eval({"overall_score": -0.7, "label": "very_negative"}, llm)
    assert ev.verdict == "ok"
    assert llm.calls == 0


def test_区間外のラベルとスコアは致命かつ修正可能():
    llm = _LLMSaysInconsistent()
    ev = _eval({"overall_score": 0.8, "label": "negative"}, llm)
    assert llm.calls == 0
    assert ev.verdict == "ok_with_notes"
    assert any("inconsistent" in i.message.lower() and i.fixable for i in ev.critical_issues)
    assert ev.retryable is True
