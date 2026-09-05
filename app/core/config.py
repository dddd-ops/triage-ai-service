import os
from pathlib import Path
from pydantic import BaseModel
from typing import Optional
from dotenv import load_dotenv

# .env の読み込み。
# Settings クラスは定義された瞬間に os.getenv を評価するため、
# クラス定義より「前」に読み込まないと全ての値が None / 既定値になる。
# （元コードは load_dotenv が test_manual.py にしか無く、uvicorn 起動時に .env が効かなかった）
load_dotenv(Path(__file__).resolve().parents[2] / ".env")


class Settings(BaseModel):
    OPENAI_API_KEY: str | None = os.getenv("OPENAI_API_KEY")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-3.5-turbo")  # GPT-4も使用可能
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "info")
    SERVICE_PORT: int = int(os.getenv("SERVICE_PORT", "8080"))

    # MCP Settings
    CRM_MCP_ENDPOINT: str = os.getenv("CRM_MCP_ENDPOINT", "https://api.crm-system.com/v1")
    CRM_CLIENT_ID: str = os.getenv("CRM_CLIENT_ID", "")
    CRM_CLIENT_SECRET: str = os.getenv("CRM_CLIENT_SECRET", "")
    CRM_TOKEN_URL: str = os.getenv("CRM_TOKEN_URL", "")

    BILLING_MCP_ENDPOINT: str = os.getenv("BILLING_MCP_ENDPOINT", "https://api.billing-system.com/v1")
    BILLING_API_KEY: str = os.getenv("BILLING_API_KEY", "")

    KNOWLEDGE_MCP_ENDPOINT: str = os.getenv("KNOWLEDGE_MCP_ENDPOINT", "https://api.knowledge-base.com/v1")
    KNOWLEDGE_API_TOKEN: str = os.getenv("KNOWLEDGE_API_TOKEN", "")

    # Redis (optional, for caching)
    REDIS_HOST: Optional[str] = os.getenv("REDIS_HOST")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_PASSWORD: Optional[str] = os.getenv("REDIS_PASSWORD")

    # LangChain Settings (Phase 4)
    # .envファイルのコメント（#以降）を除去してから評価
    _use_langchain = os.getenv("USE_LANGCHAIN", "false").strip().split("#")[0].strip().lower()
    USE_LANGCHAIN: bool = _use_langchain == "true"
    _langchain_tracing = os.getenv("LANGCHAIN_TRACING", "false").strip().split("#")[0].strip().lower()
    LANGCHAIN_TRACING: bool = _langchain_tracing == "true"
    # LANGCHAIN_TRACING_V2も同様にコメントを除去
    _langchain_tracing_v2 = os.getenv("LANGCHAIN_TRACING_V2", "false").strip().split("#")[0].strip().lower()
    # 環境変数として設定（LangChainServiceで使用）
    if _langchain_tracing_v2:
        os.environ["LANGCHAIN_TRACING_V2"] = _langchain_tracing_v2
    _langchain_project = os.getenv("LANGCHAIN_PROJECT", "").strip().split("#")[0].strip()
    LANGCHAIN_PROJECT: Optional[str] = _langchain_project or None


settings = Settings()
