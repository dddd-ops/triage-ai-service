# AIマイクロサービス解説（初心者向け）

## 1. ローカル実行 vs Docker実行の違い

### ローカル実行
```bash
cd apps/ai-service
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

**意味：**
- **あなたのPCに直接Pythonをインストール**して実行する方法
- コードを直接実行するため、**変更が即座に反映**される（ホットリロード）
- 開発中に**素早く試す**のに最適

**例えるなら：** レストランで料理を直接食べるイメージ（すぐに味見できる）

### Docker実行
```bash
docker build -t ai-service:local -f apps/ai-service/Dockerfile apps/ai-service
docker run -e OPENAI_API_KEY=*** -p 8080:8080 ai-service:local
```

**意味：**
- **仮想コンテナ（Docker）の中**で実行する方法
- 本番環境と同じ環境を**再現**できる
- コード変更後は**再ビルドが必要**（本番に近い動き）

**例えるなら：** お弁当箱に詰めて持ち運ぶイメージ（どこでも同じ環境で動く）

### なぜ2つの方法があるのか？

**段階的にテストするため：**

1. **ローカル実行** → コードの基本的な動作確認
   - 「このコードは動くか？」を素早く確認
   - エラーがあればすぐに修正

2. **Docker実行** → 本番環境に近い形での動作確認
   - 「本番環境でも動くか？」を確認
   - 依存関係や環境設定の不整合を発見

**まとめ：**
- **ローカル** = 開発中の素早い確認（Docker不要）
- **Docker** = 本番環境の再現確認（Docker必須）
- 両方試すことで、**段階的に問題を発見**できる

---

## 2. AIマイクロサービスの全体像

### 役割
他のサービス（auth-serviceなど）から「このチケットをAIで分析して」と依頼されると、OpenAI APIを使って分析結果を返す専門サービス。

### ファイル構成と役割

```
apps/ai-service/
├── app/
│   ├── main.py              # アプリのエントリーポイント（起動設定）
│   ├── core/
│   │   ├── config.py        # 設定管理（環境変数の読み込み）
│   │   └── logging.py       # ログ設定
│   ├── models/
│   │   └── schemas.py       # データの型定義（リクエスト/レスポンスの形式）
│   ├── routers/
│   │   └── analysis.py      # APIエンドポイント定義
│   └── services/
│       └── openai_service.py # OpenAI API呼び出しロジック
├── Dockerfile               # Dockerイメージの作り方
├── requirements.txt         # Pythonライブラリ一覧
└── README.md                # 使い方説明書
```

### データの流れ（リクエストからレスポンスまで）

```
1. クライアント → POST /v1/analysis
   「チケット123を分析して（分類、感情分析、緊急度判定）」

2. routers/analysis.py
   → リクエストを受け取る
   → services/openai_service.py を呼び出す

3. services/openai_service.py
   → OpenAI APIに実際に問い合わせる
   → 結果を返す

4. routers/analysis.py
   → 結果を整形して返す

5. クライアント ← レスポンス
   {
     "job_id": "xxx",
     "status": "completed",
     "results": {
       "classification": {"category": "technical_issue", "confidence": 0.85},
       "sentiment": {"overall_score": 0.2, "label": "neutral"},
       "urgency": {"score": 0.6, "level": "high"}
     }
   }
```

### 各ファイルの詳細解説

#### `main.py` - アプリの心臓部
- FastAPIアプリを作成
- `/health` エンドポイント（生存確認）
- エラーハンドリング（予期しないエラーをキャッチ）
- ルーターを登録（`/v1` の下に `/analysis` を追加）

#### `core/config.py` - 設定管理
```python
OPENAI_API_KEY: str | None = os.getenv("OPENAI_API_KEY")
```
- 環境変数から設定を読み込む
- 例：`OPENAI_API_KEY` が設定されていないとエラー

#### `core/logging.py` - ログ設定
- ログの出力形式を設定
- 例：`2024-01-01 12:00:00 | INFO | analysis started`

#### `models/schemas.py` - データの型定義
- リクエスト/レスポンスの形式を定義
- 例：`AnalysisRequest` = リクエストに必要な項目（ticket_id, analysis_types など）

#### `routers/analysis.py` - APIエンドポイント
- `POST /v1/analysis` を定義
- リクエストを受け取り、サービスを呼び出し、レスポンスを返す

#### `services/openai_service.py` - ビジネスロジック
- OpenAI APIとの実際の通信
- `classify()`: 分類
- `sentiment()`: 感情分析
- `urgency()`: 緊急度判定
- `similar_tickets()`: 類似チケット検索

---

## 3. auth-serviceとの構造の違い

### auth-service（Express.js / TypeScript）の構造

```
apps/auth-service/src/
├── controllers/        # HTTPリクエストを処理（Express.jsの慣習）
├── middleware/         # リクエスト前後の処理（認証、ログ、エラーハンドリング）
├── routes/            # ルート定義（どのURLでどのコントローラーを呼ぶか）
├── services/          # ビジネスロジック（認証、チケット管理など）
└── utils/             # 共通ユーティリティ（ログ、エラー処理など）
```

### ai-service（FastAPI / Python）の構造

```
apps/ai-service/app/
├── routers/           # ルート定義 + HTTPリクエスト処理（FastAPIの慣習）
├── services/          # ビジネスロジック（OpenAI API呼び出し）
├── models/            # データの型定義
└── core/              # 設定、ログなど
```

### なぜ違いがあるのか？

#### 1. **フレームワークの思想の違い**

**Express.js（auth-service）:**
- **MVC（Model-View-Controller）パターン**を推奨
- `routes` → `controllers` → `services` という明確な分離
- `middleware` でリクエスト前後の処理を分離

**FastAPI（ai-service）:**
- **シンプルなルーター中心**の設計
- `routers` にHTTP処理とビジネスロジックの呼び出しをまとめる
- デコレータ（`@router.post()`）で簡潔に定義

#### 2. **Pythonの文化**

**Pythonの哲学：**
- 「シンプルさ」を重視
- 必要最小限のファイル構成
- フレームワークが多くの機能を内蔵（FastAPIは自動でバリデーション、ドキュメント生成など）

**TypeScript/Express.jsの文化：**
- 「明示的な分離」を重視
- 各層（controller, service, middleware）を明確に分ける
- 開発者が細かく制御できる

#### 3. **middlewareがない理由**

**FastAPIでは：**
- **依存性注入（Dependencies）**で同等の機能を実現
- 例：`@router.post("/analysis", dependencies=[Depends(authenticate)])`
- 必要になったら追加可能

**Express.jsでは：**
- `app.use(authMiddleware)` のように明示的にmiddlewareを登録
- より明示的な制御

#### 4. **utilsがない理由**

**現時点では：**
- まだ小さなサービスなので、`core/` に設定やログをまとめている
- 共通ユーティリティが増えたら `utils/` を作成可能

**auth-serviceでは：**
- 大きなサービスなので、`utils/` で共通機能を整理

### まとめ表

| 項目 | auth-service (Express) | ai-service (FastAPI) | 理由 |
|------|------------------------|----------------------|------|
| **HTTP処理** | `controllers/` | `routers/` | フレームワークの慣習 |
| **ルート定義** | `routes/` | `routers/`（同じファイル内） | FastAPIは統合設計 |
| **ビジネスロジック** | `services/` | `services/` | 同じ |
| **ミドルウェア** | `middleware/` | 依存性注入（将来追加可能） | FastAPIの設計思想 |
| **共通機能** | `utils/` | `core/`（小規模） | 規模による |

### 実際のコード比較

#### Express.js（auth-service）の場合
```typescript
// routes/tickets.routes.ts
router.use(authMiddleware.requireAuth);  // middlewareを明示的に登録
router.get("/", ticketsController.getAll);  // controllerを呼び出し

// controllers/tickets.controller.ts
async getAll(req, res) {
  const tickets = await ticketsService.getAll();  // serviceを呼び出し
  res.json(tickets);
}
```

#### FastAPI（ai-service）の場合
```python
# routers/analysis.py
@router.post("/analysis")  # デコレータでルート定義
async def run_analysis(payload: AnalysisRequest):
    ai = OpenAIService()  # 直接serviceを呼び出し
    results = ai.classify(...)
    return results  # 自動でJSONに変換
```

### どちらが正しい？

**両方とも正しい！**
- **Express.js** = 明示的で細かい制御が可能（大規模向け）
- **FastAPI** = シンプルで素早く開発（中規模向け）

**重要：**
- プロジェクト内で**一貫性**を保つことが大切
- auth-serviceはExpress.js、ai-serviceはFastAPIという**マイクロサービス**の設計として問題なし

---

## 4. 今後の拡張ポイント

### middlewareが必要になった場合

```python
# app/core/dependencies.py
from fastapi import Depends, HTTPException
from app.services.auth_service import verify_token

async def authenticate(token: str = Header(...)):
    if not verify_token(token):
        raise HTTPException(status_code=401)
    return token

# routers/analysis.py
@router.post("/analysis", dependencies=[Depends(authenticate)])
async def run_analysis(...):
    ...
```

### utilsが必要になった場合

```python
# app/utils/validation.py
def validate_ticket_id(ticket_id: int) -> bool:
    ...

# app/utils/errors.py
class AIAnalysisError(Exception):
    ...
```

---

## まとめ

1. **ローカル実行** = 素早い開発・テスト
2. **Docker実行** = 本番環境の再現・確認
3. **構造の違い** = フレームワークの思想の違い（どちらも正しい）
4. **必要に応じて拡張** = middlewareやutilsは後から追加可能
