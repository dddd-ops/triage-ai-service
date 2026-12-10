"""分類の呼び先切替（CLASSIFICATION_PROVIDER）の単体テスト。
OpenAI も Bedrock も実際には呼ばず、差し替えが分類だけに効くことを確かめる。"""

import asyncio

from app.agents.task_executor_agent import TaskExecutorAgent
from app.core.config import settings
from app.models.agent_schemas import Task
from app.services.bedrock_service import BedrockReply


class _StubBedrock:
    """BedrockService の代役。呼ばれた回数と引数を記録する"""

    def __init__(self, data):
        self.data = data
        self.calls = []

    async def classify(self, ticket_title, ticket_content, context_info=""):
        self.calls.append((ticket_title, ticket_content, context_info))
        return BedrockReply(
            data=self.data, usage={"input_tokens": 1000, "output_tokens": 50}, model="anthropic.claude-stub"
        )


class _NoOpenAI:
    """OpenAI 経路が呼ばれたら分かるように、属性アクセスで失敗する代役"""

    def __getattr__(self, name):
        raise AssertionError(f"OpenAI 経路が呼ばれた: {name}")


def _task(task_type="classification"):
    return Task(
        id="t1",
        type=task_type,
        ticket_id=1,
        ticket_title="請求金額について",
        ticket_content="先月の2倍になっています",
        context=None,
    )


def test_bedrock指定なら分類はBedrock経由で動きOpenAIは呼ばれない(monkeypatch):
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "bedrock")
    stub = _StubBedrock({"category": "billing", "confidence": 0.95, "flags": [], "reasoning": "金額の問合せ"})
    agent = TaskExecutorAgent(_NoOpenAI(), bedrock_service=stub)
    result = asyncio.run(agent.execute_task(_task()))
    assert result.success is True
    assert result.result["category"] == "billing"
    assert result.result["confidence"] == 0.95
    assert result.model_used == "anthropic.claude-stub"
    assert result.tokens_used == 1050
    assert stub.calls == [("請求金額について", "先月の2倍になっています", "")]


def test_bedrockが無効カテゴリを返してもotherに丸める(monkeypatch):
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "bedrock")
    stub = _StubBedrock({"category": "billing_question", "confidence": 1.4, "reasoning": "r"})
    agent = TaskExecutorAgent(_NoOpenAI(), bedrock_service=stub)
    result = asyncio.run(agent.execute_task(_task()))
    assert result.result["category"] == "other"
    assert result.result["confidence"] == 1.0
    assert result.result["flags"] == []


def test_bedrockが失敗したらルールベースのフォールバックに落ちる(monkeypatch):
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "bedrock")

    class _Broken:
        async def classify(self, *a, **k):
            raise RuntimeError("Bedrock の認証に失敗")

    agent = TaskExecutorAgent(_NoOpenAI(), bedrock_service=_Broken())
    result = asyncio.run(agent.execute_task(_task()))
    assert result.success is True  # 例外は握り、フォールバック結果が返る（従来の OpenAI 経路と同じ振る舞い）
    assert "フォールバック" in result.result["reasoning"]
    assert result.model_used is None
    assert "Bedrock の認証に失敗" in agent.last_classification_error  # 落ちた理由が残る


def test_openai指定ならBedrockは呼ばれない(monkeypatch):
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "openai")
    monkeypatch.setattr(settings, "USE_LANGCHAIN", False)

    class _OpenAIStub:
        async def chat_completion_json(self, messages, temperature=None, max_tokens=None):
            return {"category": "billing", "confidence": 0.8, "reasoning": "r"}

    stub = _StubBedrock({"category": "other", "confidence": 0.1})
    agent = TaskExecutorAgent(_OpenAIStub(), bedrock_service=stub)
    result = asyncio.run(agent.execute_task(_task()))
    assert result.result["category"] == "billing"
    assert stub.calls == []


def test_anthropic指定でも同じ係の形で分類が動く(monkeypatch):
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "anthropic")
    stub = _StubBedrock({"category": "how_to", "confidence": 0.9, "flags": [], "reasoning": "使い方の質問"})
    agent = TaskExecutorAgent(_NoOpenAI(), bedrock_service=stub)
    result = asyncio.run(agent.execute_task(_task()))
    assert result.result["category"] == "how_to"
    assert len(stub.calls) == 1


def test_anthropic指定ならClaudeAPI直結の係が選ばれる(monkeypatch):
    from app.services.bedrock_service import BedrockService, ClaudeApiService

    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "anthropic")
    assert isinstance(TaskExecutorAgent(_NoOpenAI())._bedrock(), ClaudeApiService)
    monkeypatch.setattr(settings, "CLASSIFICATION_PROVIDER", "bedrock")
    svc = TaskExecutorAgent(_NoOpenAI())._bedrock()
    assert isinstance(svc, BedrockService) and not isinstance(svc, ClaudeApiService)
