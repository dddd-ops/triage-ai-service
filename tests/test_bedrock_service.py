"""Bedrock 呼び出し係の単体テスト。実際の AWS は呼ばず、偽クライアントで確かめる。"""
import asyncio
from types import SimpleNamespace

import pytest

from app.services.bedrock_service import (
    JSON_ONLY_INSTRUCTION,
    BedrockService,
    ClaudeApiService,
    build_classification_messages,
    parse_json_block,
)


# ---- JSON の取り出し -------------------------------------------------------------

def test_そのままのJSONを読める():
    assert parse_json_block('{"category": "billing", "confidence": 0.9}') == {"category": "billing", "confidence": 0.9}


def test_コードフェンス付きでも読める():
    text = "```json\n{\"category\": \"how_to\", \"flags\": []}\n```"
    assert parse_json_block(text)["category"] == "how_to"


def test_前後に説明文があっても波括弧の範囲を読む():
    text = "分類結果は次のとおりです。\n{\"category\": \"other\", \"confidence\": 0.7}\n以上です。"
    assert parse_json_block(text)["category"] == "other"


def test_JSONが無ければValueError():
    with pytest.raises(ValueError):
        parse_json_block("カテゴリは billing だと思います")


# ---- プロンプトの組み立て -----------------------------------------------------------

def test_OpenAI経路と同じ分類プロンプトが展開される():
    system_text, user_text = build_classification_messages("ログインできない", "認証エラーが出ます")
    # カテゴリ定義と振り分けルールが system に入り、件名と本文が user に入る
    assert "tech_trouble" in system_text and "Routing rules" in system_text
    assert system_text.rstrip().endswith(JSON_ONLY_INSTRUCTION)
    assert "Title: ログインできない" in user_text and "Content: 認証エラーが出ます" in user_text
    # LangChain のテンプレート変数（{ticket_title} 等）が未展開のまま残っていないこと
    assert "{ticket_title}" not in user_text and "{examples_text}" not in system_text


# ---- 呼び出しと結果の形 -------------------------------------------------------------

class _FakeMessages:
    def __init__(self, text: str, stop_reason: str = "end_turn"):
        self.text = text
        self.stop_reason = stop_reason
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.text)],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=80),
            stop_reason=self.stop_reason,
        )


class _FakeClient:
    def __init__(self, text: str, stop_reason: str = "end_turn"):
        self.messages = _FakeMessages(text, stop_reason)


def test_分類は同じプロンプトで呼ばれ_dictと使用量が返る():
    fake = _FakeClient('{"category": "billing", "confidence": 0.92, "flags": ["complaint"], "reasoning": "返金要求"}')
    svc = BedrockService(client=fake, model_id="anthropic.claude-test", region="ap-northeast-1")
    reply = asyncio.run(svc.classify("返金してほしい", "二重に課金されました"))
    assert reply.data["category"] == "billing"
    assert reply.usage == {"input_tokens": 1200, "output_tokens": 80}
    assert reply.total_tokens == 1280
    assert reply.model == "anthropic.claude-test"
    call = fake.messages.calls[0]
    assert call["model"] == "anthropic.claude-test"
    assert "temperature" not in call  # Claude 5 系は temperature を受け付けないため渡さない
    assert call["messages"] == [{"role": "user", "content": call["messages"][0]["content"]}]
    assert "Title: 返金してほしい" in call["messages"][0]["content"]


def test_拒否応答は例外になる():
    fake = _FakeClient("", stop_reason="refusal")
    svc = BedrockService(client=fake)
    with pytest.raises(RuntimeError):
        asyncio.run(svc.classify("a", "b"))


def test_JSONでない応答は例外になりフォールバック側に渡る():
    fake = _FakeClient("billing です")
    svc = BedrockService(client=fake)
    with pytest.raises(ValueError):
        asyncio.run(svc.classify("a", "b"))


# ---- Claude API 直結版（接続口とモデルIDだけが違う）-------------------------------------

def test_ClaudeAPI版は接頭辞なしのモデルIDで同じ形の呼び出しをする():
    fake = _FakeClient('{"category": "tech_trouble", "confidence": 0.9, "flags": [], "reasoning": "障害"}')
    svc = ClaudeApiService(client=fake)
    assert not svc.model_id.startswith("anthropic.")
    reply = asyncio.run(svc.classify("ログインできない", "認証エラー"))
    assert reply.data["category"] == "tech_trouble"
    call = fake.messages.calls[0]
    assert call["model"] == svc.model_id and "temperature" not in call
    assert svc.label == "Claude API"


def test_ClaudeAPI版の実クライアントはAPIキー方式で作られる(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    from anthropic import AsyncAnthropic
    assert isinstance(ClaudeApiService().client, AsyncAnthropic)


def test_末尾のカンマが付いたJSONでも取り出せる():
    # 2026-11-29 の再測定で Sonnet 5 が30件中3〜4件、閉じ括弧の前に「, 」を残して返し、取り出しに失敗してフォールバックに落ちた
    text = '{"category": "how_to", "confidence": 0.9, "flags": [], "reasoning": "製品仕様の質問", }'
    assert parse_json_block(text)["category"] == "how_to"
    text2 = '{"category": "other", "confidence": 0.8, "flags": ["complaint",], "reasoning": "r"}'
    assert parse_json_block(text2)["flags"] == ["complaint"]
