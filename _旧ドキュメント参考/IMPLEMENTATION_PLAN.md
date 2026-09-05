# AIマイクロサービス実装計画：MCP統合と自律型生成AI

## 認識確認

### ✅ 現在の実装状況
- **基本的なOpenAI API呼び出し**: ✅ 実装済み
- **MCP（Model Context Protocol）統合**: ❌ 未実装（auth-service側には存在）
- **自律型生成AIエージェント**: ❌ 未実装

### 🎯 実装目標

#### 1. MCP統合
- **目的**: 外部システム（CRM、請求、ナレッジベース）からコンテキスト情報を取得
- **用途**: AI分析の精度向上（顧客情報、過去の解決例、関連記事などを活用）

#### 2. 自律型生成AIエージェント
- **アーキテクチャ**:
  ```
  タスク実行AIエージェント
      ↓ (結果を生成)
  品質評価AIエージェント
      ↓ (評価)
  問題あり？ → タスク実行AIにフィードバック → 再実行
  問題なし？ → 次のステップへ / ユーザーに返答
  ```

## 実装計画

### Phase 1: MCP統合基盤

#### ファイル構成
```
apps/ai-service/app/
├── services/
│   ├── openai_service.py          # 既存
│   ├── mcp_gateway_service.py     # 新規: MCP接続管理
│   └── context_enrichment_service.py  # 新規: コンテキスト収集
├── agents/
│   ├── task_executor_agent.py     # 新規: タスク実行エージェント
│   ├── quality_evaluator_agent.py # 新規: 品質評価エージェント
│   └── orchestrator.py            # 新規: エージェント間の調整
└── models/
    └── agent_schemas.py           # 新規: エージェント用型定義
```

#### 機能詳細

**1. MCP Gateway Service**
- MCP接続の管理（CRM、請求、ナレッジベース）
- リクエスト/レスポンスの統一インターフェース
- エラーハンドリング、リトライ、キャッシュ

**2. Context Enrichment Service**
- チケット情報から必要なコンテキストを収集
- MCP経由で外部データを取得
- データを統合して分析用コンテキストを構築

### Phase 2: 自律型AIエージェント

#### エージェント設計

**1. Task Executor Agent（タスク実行エージェント）**
```python
class TaskExecutorAgent:
    def execute_task(self, task: Task, context: EnrichedContext) -> TaskResult:
        # OpenAI APIを使ってタスクを実行
        # 例: チケット分類、感情分析、緊急度判定など
        pass
```

**2. Quality Evaluator Agent（品質評価エージェント）**
```python
class QualityEvaluatorAgent:
    def evaluate_result(self, task_result: TaskResult, criteria: QualityCriteria) -> Evaluation:
        # タスク実行結果を評価
        # - 正確性チェック
        # - 完全性チェック
        # - 一貫性チェック
        # - 問題があれば具体的なフィードバックを生成
        pass
```

**3. Orchestrator（調整役）**
```python
class AgentOrchestrator:
    def run_autonomous_analysis(self, ticket_id: int) -> AnalysisResult:
        # 1. コンテキスト収集
        # 2. タスク実行エージェントで分析
        # 3. 品質評価エージェントで評価
        # 4. 問題があれば再実行（最大N回）
        # 5. 問題なければ結果を返す
        pass
```

#### フィードバックループ
```
実行 → 評価 → 問題検出 → フィードバック生成 → 再実行
         ↓
      問題なし → 結果返却
```

### Phase 3: 商用レベルの実装

#### 追加機能
1. **エージェント間の通信プロトコル**
   - タスク定義の標準化
   - 結果のフォーマット統一
   - フィードバック形式の定義

2. **エラーハンドリングとリトライ**
   - 最大再試行回数の設定
   - タイムアウト処理
   - 部分的成功の処理

3. **ログと監視**
   - エージェントごとの実行ログ
   - 品質評価の履歴
   - 再実行回数の統計

4. **設定管理**
   - エージェントの設定（温度、最大トークンなど）
   - 品質評価の閾値設定
   - MCP接続設定

## 実装順序

1. ✅ **基本的なOpenAI API呼び出し**（完了）
2. 🔄 **MCP Gateway Service**（次に実装）
3. 🔄 **Context Enrichment Service**
4. 🔄 **Task Executor Agent**
5. 🔄 **Quality Evaluator Agent**
6. 🔄 **Orchestrator**
7. 🔄 **フィードバックループ実装**
8. 🔄 **商用レベルのエラーハンドリング・監視**

## 期待される成果

### 学習目標
- ✅ MCPプロトコルの実装方法
- ✅ 自律型AIエージェントの設計パターン
- ✅ エージェント間の通信とフィードバックループ
- ✅ 商用レベルのコード構成とエラーハンドリング

### ビジネス価値
- 📈 AI分析の精度向上（コンテキスト情報の活用）
- 🔄 自動品質保証（評価エージェントによる検証）
- ⚡ 効率的な処理（問題の自動修正）
