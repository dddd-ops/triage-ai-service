# Phase 4: LangChain/LangGraph統合 - 実装ガイド

## 実装完了項目

### Phase 4.1: LangChain基本セットアップ ✅

1. **依存関係の追加**
   - `langchain==0.3.0`
   - `langchain-openai==0.2.0`
   - `langchain-core==0.3.0`
   - `langgraph==0.2.0`（将来のワークフロー管理用）
   - `langsmith==0.2.0`（トレーシング用）

2. **LangChainServiceの作成**
   - `app/services/langchain_service.py`
   - JSON mode対応
   - プロンプトテンプレート機能
   - チェーン構築機能

3. **OpenAIServiceへの統合**
   - LangChain使用のオプション追加
   - 自動フォールバック機能
   - 後方互換性の維持

4. **設定の追加**
   - `USE_LANGCHAIN`: LangChain使用の切り替え
   - `LANGCHAIN_TRACING`: LangSmithトレーシング
   - `LANGCHAIN_PROJECT`: プロジェクト名

## 使用方法

### LangChainを有効化

`.env`ファイルに以下を追加：

```env
USE_LANGCHAIN=true
```

### コードでの使用

```python
from app.services.openai_service import OpenAIService

# LangChainを使用（設定で有効化されている場合）
service = OpenAIService()

# または明示的に指定
service = OpenAIService(use_langchain=True)

# 通常通り使用（内部でLangChainが使用される）
result = await service.chat_completion_json(messages=[...])
```

## 次のステップ

### Phase 4.2: 段階的な移行

1. **TaskExecutorAgentの移行**
   - 分類タスクをLangChainプロンプトテンプレートに移行
   - 感情分析タスクをLangChainプロンプトテンプレートに移行
   - 緊急度判定タスクをLangChainプロンプトテンプレートに移行

2. **QualityEvaluatorAgentの移行**
   - 評価プロンプトをLangChainテンプレートに移行
   - チェーン構築による評価フローの改善

### Phase 4.3: LangGraph統合（オプション）

1. **ワークフロー定義**
   - エージェント間のワークフローをLangGraphで定義
   - 状態管理とルーティング

2. **可視化**
   - LangGraphの可視化機能を活用

## 利点

### LangChainの利点

1. **プロンプト管理**: テンプレート化されたプロンプト管理
2. **チェーン構築**: 複雑な処理フローの組み立て
3. **出力パーシング**: 構造化出力の自動パース
4. **拡張性**: ツール、メモリ、エージェント機能の追加が容易

### 段階的移行の利点

1. **リスク低減**: 既存機能を壊さない
2. **テスト容易性**: 段階的にテスト可能
3. **ロールバック**: 問題があれば簡単に戻せる

## 注意事項

- LangChainはオプション機能です。`USE_LANGCHAIN=false`の場合は通常のOpenAI APIを使用します
- LangChain使用時も、エラー時は自動的にOpenAI APIにフォールバックします
- 既存のコードは変更不要です（後方互換性を維持）
