"""回答案の期待トーン（No.64）。
期待トーンはモデルの自己申告（result["tone"]）ではなく、感情ラベルから規則で決める（2値）：
negative／very_negative → empathetic、それ以外（neutral・positive・very_positive・未実行）→ professional。
トーン不一致は致命ではなく軽微（合否に影響しない）。"""

import asyncio
from datetime import datetime

import pytest

from app.agents.quality_evaluator_agent import QualityEvaluatorAgent
from app.agents.task_executor_agent import TaskExecutorAgent
from app.core.config import settings
from app.core.quality_config import expected_tone_for
from app.models.agent_schemas import QualityCriteria, Task, TaskResult


# --- 規則そのもの -----------------------------------------------------------------
@pytest.mark.parametrize(
    "label,expected",
    [
        ("very_negative", "empathetic"),
        ("negative", "empathetic"),
        ("neutral", "professional"),
        ("positive", "professional"),
        ("very_positive", "professional"),
        (None, "professional"),
        ("unknown_label", "professional"),
    ],
)
def test_期待トーンは感情ラベルから2値で決まる(label, expected):
    assert expected_tone_for(label) == expected


# --- 評価器 ---------------------------------------------------------------------
class _ToneLLM:
    """evaluate_tone に渡された expected_tone を記録し、常に「不一致」と答える代役"""

    def __init__(self):
        self.expected = []

    async def evaluate_tone(self, text, expected_tone, context=None):
        self.expected.append(expected_tone)
        return {"appropriate": False, "detected_tone": "friendly", "confidence": 0.9, "reasoning": "r"}

    async def evaluate_usefulness(self, original_query, generated_response, context=None):
        return {"useful": True, "helpfulness_score": 0.9, "confidence": 0.9, "missing_elements": []}


def _eval(result: dict, analysis_results=None):
    meta = {"task_type": "response_generation", "ticket_content": "教えてください"}
    if analysis_results is not None:
        meta["analysis_results"] = analysis_results
    tr = TaskResult(
        task_id="t", success=True, result=result, execution_time_ms=1, timestamp=datetime.utcnow(), metadata=meta
    )
    llm = _ToneLLM()
    ev = asyncio.run(
        QualityEvaluatorAgent(openai_service=llm).evaluate_result(tr, QualityCriteria(), "response_generation")
    )
    return ev, llm


RESULT = {"response": "ご案内します。" * 20, "tone": "friendly", "steps": ["手順1"], "confidence": 0.9, "sources": []}


def test_期待トーンは自己申告ではなく感情ラベルから取る():
    ev, llm = _eval(RESULT, {"sentiment": {"label": "negative", "overall_score": -0.4}})
    assert llm.expected == ["empathetic"]  # result["tone"]="friendly" は使われない


def test_感情がneutralなら期待トーンはprofessional():
    ev, llm = _eval(RESULT, {"sentiment": {"label": "neutral", "overall_score": 0.0}})
    assert llm.expected == ["professional"]


def test_トーン不一致は軽微でokのまま():
    ev, llm = _eval(RESULT, {"sentiment": {"label": "negative", "overall_score": -0.4}})
    assert ev.verdict == "ok"
    assert not any("Tone mismatch" in i.message for i in ev.critical_issues)
    assert any("Tone mismatch" in i.message for i in ev.minor_issues)


def test_感情未実行なら既定professionalで評価し軽微の参考を残す():
    ev, llm = _eval(RESULT, None)
    assert llm.expected == ["professional"]
    assert ev.verdict == "ok"
    assert any("感情" in i.message and "professional" in i.message for i in ev.minor_issues)


# --- 実行係（回答案プロンプトに同じ期待トーンを渡す） -----------------------------------
class _LangChainStub:
    def __init__(self):
        self.inputs = []

    async def invoke_chain(self, prompt_template, input_variables, temperature=None, max_tokens=None):
        self.inputs.append(input_variables)
        return {"response": "本文" * 60, "tone": "empathetic", "steps": ["s"], "confidence": 0.9}


class _OpenAIStub:
    def __init__(self):
        self.langchain_service = _LangChainStub()


def _run_response(context):
    svc = _OpenAIStub()
    task = Task(
        id="t1", type="response_generation", ticket_id=1, ticket_title="件名", ticket_content="本文", context=context
    )
    result = asyncio.run(TaskExecutorAgent(svc).execute_task(task))
    return result, svc.langchain_service.inputs[-1]


def test_回答案プロンプトに感情から決めた期待トーンが渡る(monkeypatch):
    monkeypatch.setattr(settings, "USE_LANGCHAIN", True)
    result, sent = _run_response({"analysis_results": {"sentiment": {"label": "very_negative", "overall_score": -0.8}}})
    assert "期待トーン: empathetic" in sent["context_info"]
    assert result.result["expected_tone"] == "empathetic"
    assert result.metadata["analysis_results"]["sentiment"]["label"] == "very_negative"


def test_感情が無いときの回答案プロンプトはprofessional(monkeypatch):
    monkeypatch.setattr(settings, "USE_LANGCHAIN", True)
    result, sent = _run_response(None)
    assert "期待トーン: professional" in sent["context_info"]
    assert result.result["expected_tone"] == "professional"
