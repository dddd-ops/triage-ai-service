import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import BaseModel

# .env の読み込み。
# Settings クラスは定義された瞬間に os.getenv を評価するため、
# クラス定義より「前」に読み込まないと全ての値が None / 既定値になる。
# （元コードは load_dotenv が test_manual.py にしか無く、uvicorn 起動時に .env が効かなかった）
load_dotenv(Path(__file__).resolve().parents[2] / ".env")


class Settings(BaseModel):
    OPENAI_API_KEY: str | None = os.getenv("OPENAI_API_KEY")
    # 既定は gpt-4o-mini（2026-11-29 No.76。旧既定の gpt-3.5-turbo は OpenAI 側で廃止され 404 になる）
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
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

    # 検索（簡易RAG・2026-09-06）。根拠：02_要件定義/簡易RAG_仕様.md 5章
    # RETRIEVAL_MODE: local=自前の埋め込み検索（既定） / mcp=従来の外部ナレッジMCP
    RETRIEVAL_MODE: str = os.getenv("RETRIEVAL_MODE", "local").strip().split("#")[0].strip().lower() or "local"
    EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small").strip() or "text-embedding-3-small"
    # 2026-09-06 修正(M5): 他の設定と同じく .env のインラインコメント（#以降）を除去してから数値変換する
    # （除去しないと "3  # コメント" のような値で int()/float() が例外になる）
    RETRIEVAL_TOP_K: int = int(os.getenv("RETRIEVAL_TOP_K", "3").strip().split("#")[0].strip() or "3")
    # 類似度の下限。根拠のない初期値。第2期-2の動作確認で実測して調整する
    RETRIEVAL_MIN_SIMILARITY: float = float(
        os.getenv("RETRIEVAL_MIN_SIMILARITY", "0.40").strip().split("#")[0].strip() or "0.40"
    )

    # 分類の呼び先（第2期-4・2026-09-14）。差し替えるのは「分類」だけで、
    # 緊急度・感情・回答案・品質評価は従来どおり OpenAI を使う。
    #   openai  = 従来（LangChain 経由の OpenAI）
    #   bedrock = Amazon Bedrock の Claude（app/services/bedrock_service.py）
    #   anthropic = Anthropic の Claude API 直結（同ファイルの ClaudeApiService。2026-11-21 追加）
    CLASSIFICATION_PROVIDER: str = (
        os.getenv("CLASSIFICATION_PROVIDER", "openai").strip().split("#")[0].strip().lower() or "openai"
    )
    # Bedrock のモデルID（"anthropic." 接頭辞つき。README 10章に候補と料金）
    BEDROCK_MODEL_ID: str = (
        os.getenv("BEDROCK_MODEL_ID", "anthropic.claude-opus-5").strip().split("#")[0].strip()
        or "anthropic.claude-opus-5"
    )
    # 接続先リージョン。東京（ap-northeast-1）を既定にする。AWS_REGION があればそちらを優先
    BEDROCK_REGION: str = (os.getenv("BEDROCK_REGION") or os.getenv("AWS_REGION") or "ap-northeast-1").strip().split(
        "#"
    )[0].strip() or "ap-northeast-1"
    # 出力上限。分類の JSON は数百トークンだが、Claude 5 系は思考（thinking）分も出力に数えるため余裕を持たせる
    BEDROCK_MAX_TOKENS: int = int(os.getenv("BEDROCK_MAX_TOKENS", "2048").strip().split("#")[0].strip() or "2048")
    # Claude API 直結のモデルID（接頭辞なし）。API キーは環境変数 ANTHROPIC_API_KEY を SDK が直接読む
    ANTHROPIC_MODEL_ID: str = (
        os.getenv("ANTHROPIC_MODEL_ID", "claude-opus-5").strip().split("#")[0].strip() or "claude-opus-5"
    )

    # データ層（第3期-2・2026-12-16・No.80）。PostgreSQL＋pgvector（docker-compose.yml の db）。
    # 検索対象データ・埋め込み・監査ログ・会話ログはすべてここに置く（JSON／jsonl は実行時に読まない）。
    # ロール名は固定（アプリ用 triage_app／所有者 triage_owner。権限は db/migrations/001_init.sql）。
    # パスワードは .env にだけ置く。所有者のパスワードは移行スクリプトだけが使う。
    DB_HOST: str = os.getenv("DB_HOST", "127.0.0.1").strip().split("#")[0].strip() or "127.0.0.1"
    DB_PORT: int = int(os.getenv("DB_PORT", "5432").strip().split("#")[0].strip() or "5432")
    DB_NAME: str = os.getenv("DB_NAME", "triage").strip().split("#")[0].strip() or "triage"
    DB_APP_PASSWORD: str = os.getenv("DB_APP_PASSWORD", "")
    DB_OWNER_PASSWORD: str = os.getenv("DB_OWNER_PASSWORD", "")
    # 接続と応答の待ち時間（秒）。DB が落ちているときに画面を長く待たせない
    DB_TIMEOUT_SECONDS: int = int(os.getenv("DB_TIMEOUT_SECONDS", "5").strip().split("#")[0].strip() or "5")

    # 書き戻し（第3期-3・2026-12-26・No.81）。承認した結果を外部の CRM に1件書き込む。
    # 学習中の相手はモック CRM（scripts/mock_crm.py を別プロセス・別ポートで起動する）。
    # キーが空なら送信を試みずに「未設定」として失敗を記録する（つながらない相手に待たされないため。No.33 の教訓）。
    # 上の CRM_MCP_ENDPOINT など（分析前の顧客情報の取得。未使用）とは別の経路。
    CRM_WRITEBACK_URL: str = (
        os.getenv("CRM_WRITEBACK_URL", "http://127.0.0.1:8090").strip().split("#")[0].strip() or "http://127.0.0.1:8090"
    )
    CRM_WRITEBACK_API_KEY: str = os.getenv("CRM_WRITEBACK_API_KEY", "")
    # CRM の応答を待つ時間（秒）。送信は1回だけで自動の再試行はしない（再送は scripts/resend_crm_writebacks.py）
    CRM_WRITEBACK_TIMEOUT_SECONDS: float = float(
        os.getenv("CRM_WRITEBACK_TIMEOUT_SECONDS", "3").strip().split("#")[0].strip() or "3"
    )


settings = Settings()
