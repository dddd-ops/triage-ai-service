# Phase 4.2: 動作確認 - 実行方法

## 現在の状況

Phase 4.2のLangChainプロンプトテンプレート移行は完了しました。

## 動作確認方法

### 方法1: ローカル環境で実行（推奨）

1. Python環境のセットアップ
```bash
cd apps/ai-service
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Linux/Mac
source .venv/bin/activate

pip install -r requirements.txt
```

2. 環境変数の確認
`.env`ファイルに以下が設定されていることを確認：
```bash
OPENAI_API_KEY=your_api_key_here
USE_LANGCHAIN=true  # LangChainを有効化
```

3. テスト実行
```bash
python test_manual.py
```

### 方法2: Dockerで実行

依存関係の競合を解決する必要があります。`requirements.txt`のバージョン指定を緩和しましたが、まだ競合がある可能性があります。

```bash
cd apps/ai-service
docker build -f Dockerfile.test -t ai-service-test .
docker run --rm --env-file .env ai-service-test
```

## 確認ポイント

テストスクリプトは以下を確認します：

1. ✅ OpenAI Service: 基本的なAPI呼び出し
2. ✅ Mock Knowledge Base: 仮ナレッジベースの動作
3. ✅ Classification: カテゴリ分類（LangChainプロンプトテンプレート使用）
4. ✅ Sentiment: 感情分析（LangChainプロンプトテンプレート使用）
5. ✅ Urgency: 緊急度判定（LangChainプロンプトテンプレート使用）
6. ✅ Response Generation: 回答案生成（LangChainプロンプトテンプレート使用）
7. ✅ Quality Evaluator: 品質評価（LangChainプロンプトテンプレート使用）
8. ✅ Phase 3 LLM Evaluations: LLM評価機能
9. ✅ Phase 4.2 LangChain Integration: LangChain統合の動作確認

## LangChain使用の確認

テスト実行時に以下のメッセージが表示されます：

```
📌 LangChain使用設定: True
✅ LangChainが有効になっています
✅ LangChainServiceが初期化されています
```

## 実装完了内容

- ✅ プロンプトテンプレートの作成（タスク実行用・品質評価用）
- ✅ LangChainServiceの拡張（invoke_chainメソッド追加）
- ✅ TaskExecutorAgentの移行（全タスクタイプ対応）
- ✅ OpenAIServiceの評価メソッドの移行
- ✅ テストスクリプトの拡張（LangChain統合確認）

## 次のステップ

動作確認が完了したら、Phase 4.3（LangGraph統合）に進むことができます。
