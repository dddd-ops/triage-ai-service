# 環境変数の設定方法

## APIキーの設定ファイル

APIキーは **`apps/ai-service/.env`** ファイルで設定します。

## セットアップ手順

### 1. `.env`ファイルの作成

`apps/ai-service`ディレクトリに`.env`ファイルを作成します。

```powershell
cd apps/ai-service
```

### 2. `.env.example`をコピー

```powershell
# .env.exampleを.envにコピー
Copy-Item .env.example .env
```

### 3. APIキーを設定

`.env`ファイルを開いて、`OPENAI_API_KEY`に実際のAPIキーを設定します：

```env
OPENAI_API_KEY=sk-your-actual-api-key-here
```

**重要**: `.env`ファイルは`.gitignore`に含まれているため、Gitにコミットされません。機密情報を安全に管理できます。

## 設定可能な環境変数

### 必須設定

- `OPENAI_API_KEY`: OpenAI APIキー（必須）

### オプション設定

- `OPENAI_MODEL`: 使用するモデル（デフォルト: `gpt-3.5-turbo`）
- `LOG_LEVEL`: ログレベル（デフォルト: `info`）
- `SERVICE_PORT`: サービスポート（デフォルト: `8080`）

### MCP設定（オプション）

- `CRM_MCP_ENDPOINT`: CRMシステムのエンドポイント
- `CRM_CLIENT_ID`: CRMクライアントID
- `CRM_CLIENT_SECRET`: CRMクライアントシークレット
- `BILLING_MCP_ENDPOINT`: 請求システムのエンドポイント
- `BILLING_API_KEY`: 請求システムのAPIキー
- `KNOWLEDGE_MCP_ENDPOINT`: ナレッジベースのエンドポイント
- `KNOWLEDGE_API_TOKEN`: ナレッジベースのAPIトークン

### Redis設定（オプション）

- `REDIS_HOST`: Redisホスト
- `REDIS_PORT`: Redisポート（デフォルト: `6379`）
- `REDIS_PASSWORD`: Redisパスワード

## 動作確認

環境変数が正しく設定されているか確認：

```powershell
# PowerShellで確認
Get-Content apps/ai-service/.env
```

## 注意事項

1. **`.env`ファイルはGitにコミットしないでください**
   - `.gitignore`に含まれていますが、念のため確認してください

2. **APIキーの管理**
   - 本番環境では、環境変数やシークレット管理サービス（AWS Secrets Manager等）を使用してください

3. **複数の環境**
   - 開発環境: `.env`
   - ステージング環境: `.env.staging`
   - 本番環境: 環境変数またはシークレット管理サービス
