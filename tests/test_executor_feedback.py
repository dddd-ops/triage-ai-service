"""再試行時に評価の指摘が AI に渡ることの検証（No.72）。
2026-09-17 の勉強会で、分類・緊急度・感情の再試行は LangChain 経路にテンプレ変数しか渡さず、
_build_prompt が組むフィードバック文が使われていない（＝同じ入力の再実行になる）ことが分かった。
回答案と同じ形で context_info の末尾に「前回の指摘（必ず直すこと）」を連結することを確かめる。"""

import asyncio

import pytest

from app.agents.task_executor_agent import TaskExecutorAgent
from app.core.config import settings
from app.models.agent_schemas import AgentFeedback, Task
from app.services.bedrock_service import BedrockReply

REPLY = {
    "classification": {"category": "billing", "confidence": 0.9, "flags": [], "reasoning": "r"},
    "sentiment": {"overall_score": -0.4, "label": "negative", "key_concerns": [], "emotional_tone": "t"},
    "urgency": {
        "impact_level": "L1",
        "explicit_deadline": False,
        "data_loss": False,
        "dispute": False,
        "reasoning": "r",
    },
    "response_generation": {"response": "本文" * 60, "tone": "professional", "steps": ["s"], "confidence": 0.9},
}


class _LangChainStub:
    """langchain_service の代役。invoke_chain に渡された変数を記録する"""

    def __init__(self):
        self.inputs = []

    async def invoke_chain(self, prompt_template, input_variables, temperature=None, max_tokens=None):
        self.inputs.append(input_variables)
        # どの分析かは system プロンプトの先頭で見分ける
        system = prompt_template.messages[0].prompt.template
        if "ROUTING classifier" in system:
            return dict(REPLY["classification"])
        if "sentiment analyst" in system:
            return dict(REPLY["sentiment"])
        if "fact extractor" in system:
            return dict(REPLY["urgency"])
        return dict(REPLY["response_generation"])


class _OpenAIStub:
    def __init__(self):
        self.langchain_service = _LangChainStub()


def _task(task_type):
    return Task(
        id="t1",
        type=task_type,
        ticket_id=1,
        ticket_title="請求について",
        ticket_content="先月の金額が違います",
        context=None,
    )


def _feedback(issue="Invalid category: billing_question"):
    return AgentFeedback(
        from_agent="quality_evaluator",
        to_agent="task_executor",
        task_id="t0",
        passed=False,
        feedback_message="found 1 issue",
        specific_issues=[issue],
    )


@pytest.mark.parametrize("task_type", ["classification", "sentiment", "urgency", "response_generation"])
def test_再試行時は前回の指摘がcontext_infoに連結される(task_type, monkeypatch):
    monkeypatch.setattr(settings, "USE_LANGCHAIN", True)
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "openai")
    svc = _OpenAIStub()
    agent = TaskExecutorAgent(svc)
    result = asyncio.run(agent.execute_task(_task(task_type), _feedback()))
    assert result.success is True
    sent = svc.langchain_service.inputs[-1]["context_info"]
    assert "前回" in sent and "必ず直すこと" in sent
    assert "Invalid category: billing_question" in sent


@pytest.mark.parametrize("task_type", ["classification", "sentiment", "urgency"])
def test_初回は指摘の文が入らない(task_type, monkeypatch):
    monkeypatch.setattr(settings, "USE_LANGCHAIN", True)
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "openai")
    svc = _OpenAIStub()
    agent = TaskExecutorAgent(svc)
    asyncio.run(agent.execute_task(_task(task_type), None))
    assert "前回" not in svc.langchain_service.inputs[-1]["context_info"]


def test_Bedrock経路の分類にも前回の指摘が渡る(monkeypatch):
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "bedrock")

    class _Bedrock:
        def __init__(self):
            self.calls = []

        async def classify(self, ticket_title, ticket_content, context_info=""):
            self.calls.append(context_info)
            return BedrockReply(
                data=dict(REPLY["classification"]), usage={"input_tokens": 1, "output_tokens": 1}, model="stub"
            )

    bedrock = _Bedrock()
    agent = TaskExecutorAgent(openai_service=None, bedrock_service=bedrock)
    asyncio.run(agent.execute_task(_task("classification"), _feedback()))
    assert "Invalid category: billing_question" in bedrock.calls[-1]
