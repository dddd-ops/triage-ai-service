# Phase 4.2: LangChain統合 動作確認ガイド

## 動作確認方法

### 1. 環境変数の確認

`.env`ファイルに以下が設定されていることを確認：

```bash
OPENAI_API_KEY=your_api_key_here
USE_LANGCHAIN=true  # LangChainを有効化
```

### 2. テストスクリプトの実行

```bash
cd apps/ai-service
python test_manual.py
```

または、Dockerコンテナで実行：

```bash
cd apps/ai-service
docker build -f Dockerfile.test -t ai-service-test .
docker run --rm --env-file .env ai-service-test
```

### 3. 確認ポイント

テストスクリプトは以下を確認します：

1. **OpenAI Service**: 基本的なAPI呼び出し
2. **Mock Knowledge Base**: 仮ナレッジベースの動作
3. **Classification**: カテゴリ分類（LangChainプロンプトテンプレート使用）
4. **Sentiment**: 感情分析（LangChainプロンプトテンプレート使用）
5. **Urgency**: 緊急度判定（LangChainプロンプトテンプレート使用）
6. **Response Generation**: 回答案生成（LangChainプロンプトテンプレート使用）
7. **Quality Evaluator**: 品質評価（LangChainプロンプトテンプレート使用）
8. **Phase 3 LLM Evaluations**: LLM評価機能
9. **Phase 4.2 LangChain Integration**: LangChain統合の動作確認

### 4. LangChain使用の確認

テスト実行時に以下のメッセージが表示されます：

```
📌 LangChain使用設定: True
✅ LangChainが有効になっています
✅ LangChainServiceが初期化されています
```

### 5. 期待される動作

- **USE_LANGCHAIN=true**: LangChainプロンプトテンプレートを使用
- **USE_LANGCHAIN=false**: 通常のOpenAI APIを使用（フォールバック）

両方のモードで同じ結果が得られることを確認してください。

## トラブルシューティング

### LangChainが初期化されない

- `USE_LANGCHAIN=true`が設定されているか確認
- `langchain`、`langchain-openai`、`langchain-core`がインストールされているか確認
- エラーログを確認

### プロンプトテンプレートエラー

- `app/prompts/`ディレクトリが存在するか確認
- プロンプトテンプレートファイルが正しくインポートされているか確認

### フォールバックが発生する

- LangChain使用時にエラーが発生すると、自動的にOpenAI APIにフォールバックします
- ログに警告メッセージが表示されます
