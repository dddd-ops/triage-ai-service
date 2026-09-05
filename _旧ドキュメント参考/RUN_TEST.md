# Phase 4.2: 動作確認実行ガイド

## 動作確認方法

### 方法1: ローカル環境で実行（推奨）

1. Python環境の確認
```bash
cd apps/ai-service
python --version  # Python 3.11以上が必要
```

2. 仮想環境の作成とアクティベート（初回のみ）
```bash
python -m venv .venv

# Windows PowerShell
.venv\Scripts\Activate.ps1

# Windows CMD
.venv\Scripts\activate.bat

# Linux/Mac
source .venv/bin/activate
```

3. 依存関係のインストール
```bash
pip install -r requirements.txt
```

4. 環境変数の確認
`.env`ファイルに以下が設定されていることを確認：
```bash
OPENAI_API_KEY=your_actual_api_key
OPENAI_MODEL=gpt-3.5-turbo
USE_LANGCHAIN=true
```

5. テスト実行
```bash
python test_manual.py
```

### 方法2: Dockerで実行

依存関係の競合を解決する必要があります。

```bash
cd apps/ai-service
docker build -f Dockerfile.test -t ai-service-test .
docker run --rm --env-file .env ai-service-test
```

## 期待される出力

テストが成功すると、以下のような出力が表示されます：

```
============================================================
AIマイクロサービス 動作確認
============================================================

📌 LangChain使用設定: True
✅ LangChainが有効になっています

============================================================
1. OpenAIService の動作確認
============================================================
✅ OpenAIService動作確認成功

============================================================
2. カテゴリ分類の動作確認
============================================================
✅ 分類タスク成功
   カテゴリ: technical_issue
   信頼度: 0.95
   推論: ログイン機能に関する技術的な問題...
   実行時間: 1234ms

... (他のテストも同様に実行)

============================================================
動作確認結果サマリー
============================================================
OpenAI Service: ✅ 成功
Mock Knowledge Base: ✅ 成功
Classification: ✅ 成功
Sentiment: ✅ 成功
Urgency: ✅ 成功
Response Generation: ✅ 成功
Quality Evaluator: ✅ 成功
Phase 3 LLM Evaluations: ✅ 成功
Phase 4.2 LangChain Integration: ✅ 成功

合計: 9/9 テスト成功

🎉 すべてのテストが成功しました！
```

## トラブルシューティング

### Pythonが見つからない
- Python 3.11以上がインストールされているか確認
- パスが正しく設定されているか確認

### 依存関係のエラー
- `pip install -r requirements.txt`を再実行
- 仮想環境が正しくアクティベートされているか確認

### OpenAI API エラー
- `OPENAI_API_KEY`が正しく設定されているか確認
- APIキーが有効か確認

### LangChainが初期化されない
- `USE_LANGCHAIN=true`が設定されているか確認
- `langchain`、`langchain-openai`、`langchain-core`がインストールされているか確認
