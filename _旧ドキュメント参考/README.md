# AI Service (Python + FastAPI)

商用レベルの構成で実装したAIマイクロサービス。FastAPI + OpenAI統合、自律型AIエージェントシステム、MCP統合。

## 機能

- **カテゴリ分類**: LLMによるチケット分類
- **感情分析**: 顧客の感情を分析
- **緊急度判定**: ビジネス影響を考慮した緊急度評価
- **回答案生成**: コンテキストを活用した回答生成（新機能）
- **品質評価**: 自律型エージェントによる品質チェック
- **MCP統合**: 外部システム（CRM、請求、ナレッジベース）連携

## Endpoints

- `GET /health`: ヘルスチェック
- `POST /v1/analysis`: AI分析実行（標準形式）
- `POST /v1/analysis/autonomous`: 自律型AI分析実行（詳細結果付き）
- `GET /v1/analysis/stats`: エージェント実行統計

## 環境変数

`.env`ファイルを作成するか、環境変数を設定してください：

```bash
OPENAI_API_KEY=your_api_key_here  # 必須
OPENAI_MODEL=gpt-3.5-turbo        # デフォルト: gpt-3.5-turbo
LOG_LEVEL=info
SERVICE_PORT=8080

# LangChain設定（Phase 4）
USE_LANGCHAIN=false               # LangChainを使用する場合: true
LANGCHAIN_TRACING=false           # LangSmithトレーシングを有効化: true
LANGCHAIN_PROJECT=                # LangSmithプロジェクト名（オプション）
```

詳細は `.env.example` を参照してください。

## セットアップ

### 1. 依存関係のインストール

```bash
cd apps/ai-service
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Linux/Mac
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. 環境変数の設定

```bash
# .envファイルを作成
cp .env.example .env
# OPENAI_API_KEYを設定
```

### 3. 動作確認

#### 手動テストスクリプト

```bash
python test_manual.py
```

このスクリプトは以下をテストします：
- OpenAIServiceの動作
- カテゴリ分類
- 感情分析
- 緊急度判定
- 回答案生成
- 品質評価
- 仮ナレッジベース

#### APIサーバーの起動

```bash
uvicorn app.main:app --reload --port 8080
```

#### APIテスト（curl）

```bash
# ヘルスチェック
curl http://localhost:8080/health

# カテゴリ分類
curl -X POST http://localhost:8080/v1/analysis \
  -H "Content-Type: application/json" \
  -d '{
    "ticket_id": 123,
    "analysis_types": ["classification"]
  }'

# 包括的分析
curl -X POST http://localhost:8080/v1/analysis \
  -H "Content-Type: application/json" \
  -d '{
    "ticket_id": 123,
    "analysis_types": ["classification", "sentiment", "urgency"]
  }'

# 自律型分析（詳細結果）
curl -X POST http://localhost:8080/v1/analysis/autonomous \
  -H "Content-Type: application/json" \
  -d '{
    "ticket_id": 123,
    "analysis_types": ["classification", "response_generation"]
  }'

# 統計情報
curl http://localhost:8080/v1/analysis/stats
```

## Docker

```bash
# ビルド
docker build -t ai-service:local -f Dockerfile .

# 実行
docker run -e OPENAI_API_KEY=*** -p 8080:8080 ai-service:local
```

## 実装済み機能

### Phase 1: 基盤整備 ✅
- 評価基準・閾値の設定ファイル
- 仮ナレッジデータ
- OpenAIService（JSON mode対応、リトライ）

### Phase 2: TaskExecutorAgentのLLM化 ✅
- カテゴリ分類（Few-shot examples付き）
- 感情分析（key_concerns抽出）
- 緊急度判定（顧客ティア考慮）
- 回答案生成（コンテキスト活用）

### Phase 3: QualityEvaluatorAgentの一部LLM化 ✅
- 一貫性チェックのLLM化
- トーンチェックのLLM化
- 有用性チェックのLLM化

### Phase 4: LangChain/LangGraph統合（進行中）
- ✅ LangChain基本セットアップ
- ✅ OpenAIServiceへのLangChain統合
- ⏳ 段階的な移行（TaskExecutorAgent、QualityEvaluatorAgent）
- ⏳ LangGraphによるワークフロー管理（オプション）

**LangChainの使用**: `USE_LANGCHAIN=true`を設定することで、LangChainを使用できます。
