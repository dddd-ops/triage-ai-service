"""OpenAI のモデル名が .env の OPENAI_MODEL（settings.OPENAI_MODEL）から取られることの単体テスト（No.71）。
2026-09-14 まで LangChain 経路は quality_config の固定値 gpt-3.5-turbo を使っており、.env の指定が効いていなかった。
実際の API は呼ばない。"""

import asyncio
from types import SimpleNamespace

from app.core.config import settings
from app.services.langchain_service import LangChainService
from app.services.openai_service import OpenAIService


def _use_test_model(monkeypatch, name="gpt-test-model"):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(settings, "OPENAI_MODEL", name)
    return name


def test_LangChain経路の既定LLMはsettingsのOPENAI_MODELを使う(monkeypatch):
    name = _use_test_model(monkeypatch)
    svc = LangChainService()
    assert svc.llm.model_name == name


def test_LangChain経路でtemperatureを指定した一時LLMも同じモデルを使う(monkeypatch):
    name = _use_test_model(monkeypatch)
    svc = LangChainService()
    llm = svc._make_llm(temperature=0.5, max_tokens=123)
    assert llm.model_name == name
    assert llm.temperature == 0.5
    assert llm.max_tokens == 123


def test_直接呼び出し経路もsettingsのOPENAI_MODELを使う(monkeypatch):
    name = _use_test_model(monkeypatch)
    svc = OpenAIService(use_langchain=False)
    seen = {}

    def fake_create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="hello"))])

    monkeypatch.setattr(svc._client.chat.completions, "create", fake_create)
    result = asyncio.run(svc.chat_completion(messages=[{"role": "user", "content": "hi"}]))
    assert result == {"content": "hello"}
    assert seen["model"] == name


def test_OPENAI_MODELが未指定なら既定は廃止されていないgpt4ominiになる(monkeypatch):
    # gpt-3.5-turbo は 2026-11 に OpenAI 側で廃止（404）。.env に OPENAI_MODEL が無い環境でも動くように既定値を変える（No.76）
    import importlib

    import app.core.config as config_module

    original = config_module.settings
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)  # .env を読まずに既定値だけを見る
    try:
        reloaded = importlib.reload(config_module)
        assert reloaded.settings.OPENAI_MODEL == "gpt-4o-mini"
    finally:
        config_module.settings = original
