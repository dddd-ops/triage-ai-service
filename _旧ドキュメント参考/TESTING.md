# 動作確認ガイド

## 前提条件

1. Python 3.8以上がインストールされていること
2. `OPENAI_API_KEY`が設定されていること
3. 依存関係がインストールされていること

## クイックスタート

### 1. 環境セットアップ

```bash
cd apps/ai-service

# 仮想環境の作成（初回のみ）
python -m venv .venv

# 仮想環境の有効化
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Linux/Mac
source .venv/bin/activate

# 依存関係のインストール
pip install -r requirements.txt
```

### 2. 環境変数の設定

`.env`ファイルを作成：

```bash
# .envファイルを作成
OPENAI_API_KEY=your_api_key_here
OPENAI_MODEL=gpt-3.5-turbo
LOG_LEVEL=info
SERVICE_PORT=8080
```

または、環境変数として設定：

```powershell
# Windows PowerShell
$env:OPENAI_API_KEY="your_api_key_here"
```

### 3. 動作確認方法

#### 方法1: 手動テストスクリプト（推奨）

```bash
python test_manual.py
```

このスクリプトは以下を順番にテストします：
1. OpenAIServiceの基本動作
2. 仮ナレッジベースの検索機能
3. カテゴリ分類
4. 感情分析
5. 緊急度判定
6. 回答案生成
7. 品質評価

#### 方法2: APIサーバーを起動してテスト

```bash
# サーバー起動
uvicorn app.main:app --reload --port 8080
```

別のターミナルで：

```bash
# ヘルスチェック
curl http://localhost:8080/health

# カテゴリ分類テスト
curl -X POST http://localhost:8080/v1/analysis `
  -H "Content-Type: application/json" `
  -d '{\"ticket_id\": 123, \"analysis_types\": [\"classification\"]}'
```

## 期待される結果

### カテゴリ分類

```json
{
  "category": "technical_issue",
  "confidence": 0.85,
  "reasoning": "ログイン機能に関する技術的な問題"
}
```

### 感情分析

```json
{
  "overall_score": -0.5,
  "label": "negative",
  "key_concerns": ["サービスが使えない", "返金希望"],
  "emotional_tone": "不満が強い"
}
```

### 緊急度判定

```json
{
  "score": 0.8,
  "level": "critical",
  "business_impact": "本番環境の停止はビジネスに重大な影響",
  "factors": ["システム停止", "enterprise顧客", "サービス不可"]
}
```

### 回答案生成

```json
{
  "response": "お問い合わせいただき、ありがとうございます...",
  "tone": "empathetic",
  "steps": ["パスワードの確認", "ブラウザキャッシュのクリア", "..."],
  "next_actions": ["パスワードリセット", "サポートチームへの連絡"],
  "estimated_resolution_time": "30分-1時間",
  "confidence": 0.85
}
```

## トラブルシューティング

### エラー: OPENAI_API_KEY not found

- `.env`ファイルが正しく作成されているか確認
- 環境変数が正しく設定されているか確認

### エラー: Module not found

```bash
pip install -r requirements.txt
```

### エラー: JSON decode error

- OpenAI APIのレスポンスが正しく返っているか確認
- ネットワーク接続を確認

### エラー: Rate limit exceeded

- APIキーの使用制限を確認
- 少し待ってから再試行

## 次のステップ

動作確認が成功したら：
1. Phase 3（QualityEvaluatorAgentのLLM化）に進む
2. Phase 4（LangChain/LangGraph統合）を検討
3. 実際のデータベースとの統合
4. 本番環境へのデプロイ準備
