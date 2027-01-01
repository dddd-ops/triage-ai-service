# ai-service 構成メモ（STEP1で切り出した版）

作成日：2026-08-30
出自：`D:\projects\customer-support-system\apps\ai-service`（③・最終コミット2025-12-20）から**AI部分だけ**を切り出したもの。
目的：認証・DB・フロント・Docker・CI/CDを一旦切り離し、AI機能だけを単体で起動・改修できる状態にする。

## 1. 何をするサービスか

顧客からの問合せ文を受け取り、**カテゴリ・緊急度・感情**を分析して返すAPIサーバー。中身はLLM（OpenAI）呼び出し。

エンドポイントは3本（`/health`含めて4本）。

| メソッド | パス | 用途 |
|---|---|---|
| GET | `/health` | 生存確認。LLMを呼ばない |
| POST | `/v1/analysis` | 問合せ文を分析して結果を返す（本体） |
| POST | `/v1/analysis/autonomous` | 自己修正ループつきの詳細版 |
| GET | `/v1/analysis/stats` | 実行ログの集計 |
| GET | `/ui` | 担当者向けの簡易画面（静的 HTML 1枚。第3期-1・2026-12-13） |
| POST | `/v1/analysis/{analysis_id}/decision` | 担当者の承認／差し戻しを監査ログに1件残す（第3期-1。第3期-2 から書き先は DB の `audit_decisions` 表） |

2026-12-13（第3期-1・No.37）: `POST /v1/analysis` は要求ボディの `ticket_title` `ticket_content` `user_email` を司令塔へ渡す。未指定なら従来の固定値（Sample content）で動くため、旧来の呼び方の結果は変わらない。応答には `quality`（分析タイプごとの verdict・致命 notes・軽微 hints・retry_count）が加わった。

2026-12-17（第3期-2・No.80）: `/v1/analysis` と `/v1/analysis/autonomous` は、分析1回につき会話ログを DB に1件残す。DB に接続できないときは LLM を呼ぶ前に 503 を返す。`/decision` は会話ログに無い `analysis_id` を 404 で返す（従来はどんな ID でも記録していた）。応答の `audit_log_path` は項目を残し、値が `db:audit_decisions` になった。詳細は14章。

APIドキュメントは起動後 http://127.0.0.1:8080/docs で見られる（FastAPIが自動生成）。

## 2. フォルダの意味

```
ai-service/
├─ app/                      ← アプリ本体。ここだけ読めば処理は追える
│  ├─ main.py                起動口。FastAPIアプリを組み立てる
│  ├─ routers/analysis.py    URLと処理の対応表。外からの入口
│  ├─ agents/                ★AIの中核。今回の改修対象
│  │  ├─ orchestrator.py         全体の司令塔。どの順で動かすか
│  │  ├─ langgraph_workflow.py   LangGraphのグラフ定義（下記3参照）
│  │  ├─ task_executor_agent.py  実際に分析するLLM呼び出し
│  │  └─ quality_evaluator_agent.py  ★結果を採点する評価役。欠陥の巣
│  ├─ prompts/               LLMに渡す指示文。日本語のテンプレ
│  ├─ models/                データの型定義（入出力の契約）
│  ├─ static/index.html      担当者向けの簡易画面（第3期-1。/ui で配信。JS が /v1/analysis と /decision を呼ぶ）
│  ├─ services/              外部との通信係（OpenAI / LangChain / MCP）。db_store.py は DB の保存係（SQL を持つ唯一のファイル。第3期-2）
│  ├─ core/                  設定・ログ。config.py が .env を読む。audit_log.py は承認／差し戻しの監査ログ（第3期-1）
├─ db/                       データ層（第3期-2・14章）
│  ├─ migrations/            スキーマ変更（番号つき SQL と対の戻し用 .down.sql）
│  └─ seed/                  移行の元データ（past_tickets.json / knowledge_articles.json。埋め込みキャッシュは git 対象外）。実行時は読まない
├─ docker-compose.yml        PostgreSQL 16＋pgvector（ローカル開発用）
├─ test_manual.py            手動実行テスト。実際にAPIを叩いて動作確認する
├─ requirements.txt          必要なライブラリ一覧
├─ .env.example              環境変数のテンプレ（これをコピーして .env を作る）
├─ .env                      ★実際の設定。機密。gitignore済み・共有厳禁
├─ .venv/                    このフォルダ専用のPython環境
└─ _旧ドキュメント参考/      旧プロジェクトのmd群。★内容が古く現状と食い違う。信用しない
```

★印が、今後手を入れる場所。

## 3. AIの処理の流れ（LangGraph部分）

`langgraph_workflow.py` は5つのノードを線でつないだ「経路図」になっている。

```
タスク実行 → 品質評価 → 合否判定 ─(合格)→ 結果確定 → 終了
                            └─(不合格)→ フィードバック生成 → タスク実行に戻る（最大3回）
```

これは **Evaluator-Optimizer（自己評価して自分でやり直す）** という型。
ただし経路の骨格は人間が固定しており、LLMが自分で道具を選ぶ ReAct型の自律ではない。

## 4. STEP1で分かったこと・直したこと

### 直した：`.env` が読まれていなかった
`app/` のどこにも `load_dotenv()` が無く、呼んでいたのは `test_manual.py` だけだった。
そのため `uvicorn app.main:app` でサーバー起動すると **APIキーがNone、USE_LANGCHAINもFalse** のまま立ち上がっていた。
`app/core/config.py` の先頭に `load_dotenv()` を追加して解決（Settingsクラスは定義時に `os.getenv` を評価するため、クラス定義より前で呼ぶ必要がある）。

### 見つけた：`.env` に実APIキーが平文で存在
切り出し元の `.env` にOpenAIの実キー（`sk-proj-` 形式）が入っていた。
このフォルダには `.env` を持ち込まず、`.env.example` を用意して手で入れ直す方式にした。
**元キーは失効・再発行を推奨**（外付けドライブに平文で置かれていたため）。

### 未確認のまま残っていること
- LLMを実際に呼ぶ動作確認（APIキー設定後に `test_manual.py` で実施）
- MCP連携（`mcp_gateway_service.py`）は外部エンドポイント未設定のため動かせない

## 5. 起動手順

```
cd C:\ai_lab\ai-service
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

確認済み：`GET /health` が `{"status":"ok"}` を返すところまで動作（2026-08-30）。

## 6. 実行して分かったこと（2026-08-30・APIキー設定後）

`test_manual.py` を実行。**表示上は 10/10 成功。しかし実態は違った。**

### 最大の発見：LLM分析が全滅していた
分類・感情分析・緊急度判定の3つが、**API呼び出しに到達する前にローカルで例外**を起こし、
全てルールベースのフォールバックに落ちていた（`reasoning: 'ルールベース分類（LLM分析失敗時のフォールバック）'`）。
それでもテストは「成功」と表示される。**例外が出ずに何か返ればOK、というテスト設計だったため。**

原因は `app/prompts/task_prompts.py` の**波括弧のエスケープ漏れ**。

f-string の中では `{{` は `{` に潰れる。その結果 LangChain には一重の `{` が渡り、
LangChain はそれをテンプレート変数の開始と解釈して `ValueError: unexpected '{' in field name` を投げていた。
LangChain に「ただの波括弧」を渡すには、f-string 側で4つ重ねる必要がある。

`ResponseGenerationPromptTemplate` だけ無事なのは、**そこだけ f-string ではない**ため
（`{{` がそのまま LangChain に届き、正しくエスケープとして機能している）。

つまり **Phase 4.2 で LangChain 経路を有効にした時点から、AI分析は一度も動いていなかった。**

### 原因が見えなかった理由
`self.logger.error("Classification failed", error=str(e))` と書かれているが、
loguru の出力書式に `extra` が含まれていないため **例外の内容が一切ログに出ない**。
「失敗した」しか分からず、何が起きたか追えない状態だった。

### 精査で予測した欠陥①が、実測で裏付けられた
```
合格: False
スコア: 0.7
問題: ['Confidence too low: 0.6 < 0.7']
```
スコアは閾値 0.7 ちょうど＝ `score >= 0.7` を満たしているのに不合格。
`len(issues) == 0` の条件だけで決まっており、**閾値 0.7 は判定に効いていない**ことが実行結果で確認できた。

### リトライの空回りも再現
LangGraph の実行で `再試行回数: 2`。予測どおり、解消しない理由で再実行してコストが増えている。

### MCP のリトライ
外部エンドポイント未設定のまま5回リトライしてログを汚している。学習中は即スキップにすべき。

→ 以上は [AI学習_バックログ.xlsx] の No.28〜33 に起票済み。

## 7. 修正した内容と結果（2026-08-30）

### 修正1：プロンプトの波括弧エスケープ（`app/prompts/task_prompts.py`）
f-string の中では二重波括弧が一重に潰れる。潰れた一重の波括弧を LangChain が
「変数の差し込み口」と誤解してエラーになっていた。f-string 側で4つ重ねて解決。
あわせて JSON の出力例の書式も修正した（キー名を波括弧で囲む誤りを全4テンプレートで是正）。
Few-shot 例文（`json.dumps` 出力）の波括弧も未エスケープだったため、生成後に二重化する処理を追加。

### 修正2：例外の内容がログに出るようにした（`app/core/logging.py`, `app/__init__.py`）
`logger.error("Xxx failed", error=str(e))` の `error=` は loguru の extra に入るが、
書式に extra が無く出力されていなかった。extra がある時だけ末尾に出す書式に変更。
さらに各モジュールは loguru を直接 import しており、ログ設定が `main.py` 経由でしか
当たらなかったため、`app/__init__.py` で読み込むようにした。

### 結果（`test_manual.py` 実行、修正前 / 修正後）

| 項目 | 修正前 | 修正後 |
|---|---|---|
| LLM分析の失敗 | 9件 | 0件 |
| フォールバック発動 | 3件 | 0件 |
| LangGraph の再試行回数 | 2回 | 0回（コスト1/3） |
| 感情分析の結果 | `0.0 / neutral / 分析できませんでした` | `-0.9 / very_negative / 具体的な懸念2件` |
| 緊急度の根拠 | `ルールベース判定（LLM分析失敗時のフォールバック）` | `本番環境のシステムが完全に停止しており…` |
| MCPエラーの内容 | `MCP request failed` のみ | `OAuth2 token_url is required` 等、原因が判明 |

テストの表示は修正前も修正後も「10/10 成功」。**この表示は品質を何も保証していない。**

### 修正して初めて見えた、欠陥①のより明確な証拠
トーンチェックの結果が `合格=False, スコア=1.00` になった。
**満点なのに不合格。** 判定が `len(issues) == 0` だけで決まっており、
指摘が「〜を追加するとより良い」という改善提案1件でも不合格になる。
点数も閾値も判定に関与していないことが、これ以上なく明確に出ている。STEP2 の出発点。

### まだ直していないこと
評価ロジック本体（欠陥①〜④）は意図的に未修正。
正解セットを作って閾値を実測で決める工程（STEP2）とセットで直すため。

## 8. 開発の進め方（2026-09-05 git化・コミット前チェック導入）

このフォルダは git リポジトリになっている（`git init` 済み、既定ブランチ `main`）。
名義はこのリポジトリ限定で設定してある（PC全体の設定は変更していない）。2026-12-11 にメールを GitHub の匿名アドレス（`<ID>+<ユーザー名>@users.noreply.github.com`）へ切り替え、過去の履歴も書き換えた（12章末尾）。
GitHub への push はまだ設定していない（バックログ No.27）。

### 環境を作り直したときにやること

```
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe scripts\install_hooks.py
```

1行目は開発時だけ必要な依存（pytest / pre-commit / pre-commit-hooks）。本番実行に必要な依存は `requirements.txt` のまま。
2行目でコミット前チェックが git に登録される。**`pre_commit install` を直接使わないこと**（理由は下記）。

### コミット前に自動で走るチェック

`.pre-commit-config.yaml` に定義。`git commit` のたびに約1秒で走り、1つでも失敗するとコミットは中断される。

| チェック | 内容 |
|---|---|
| 単体テスト | `tests\` の全件（2026-12-02 時点で111件）。LLM を呼ばない純粋ロジックのみ |
| `.env` 混入ガード | ファイル名が `.env` で始まるものを拒否（`.env.example` のみ許可） |
| 秘密鍵検出 | 内容に秘密鍵らしき文字列がないか走査 |
| 巨大ファイル | 1MB 超の追加を拒否 |
| 整形 | 行末空白の削除、末尾改行の統一、JSON/YAML の壊れ検出、衝突マーカー検出 |

秘密鍵検出・巨大ファイル・整形の7項目は、共通部品 `pre-commit-hooks`（5.0.0）のチェックである。
2026-11-25 から、この部品は `.venv` に入れたものを `python -m pre_commit_hooks.<名前>` で呼んでいる。
それまでは pre-commit が部品を取り寄せて起動用の exe（`check-json.exe` など）から呼んでいたが、
その exe が Windows のアプリケーション制御に止められ（WinError 4551）、コミットが通らなくなったため切り替えた。
チェックの中身は同じで、Windows 側のセキュリティ設定は変えていない。
チェックを足すときも、外部リポジトリの参照（`repo: https://...`）ではなく `repo: local` と `python -m` の形で書く。

正解セットとの答え合わせ（精度評価）は時間と API 料金がかかるため、ここには入れていない。
区切りごとのレビュー時に人が実行するゲートとして分離している。

### テストの実行

```
.venv\Scripts\python.exe -m pytest tests -q
```

`pytest.ini` で探索先を `tests\` に限定してある。
直下の `test_manual.py` は実 OpenAI API を叩く手動確認スクリプトであり自動テストではない。
使うときは `python test_manual.py` として直接実行する。

### この環境固有の注意（日本語パス）

このリポジトリの置き場所には日本語（`01_題材_トリアージAI`）が含まれる。そのため：

- `pre_commit install` が生成するフックには venv python の絶対パスが Windows 形式で埋め込まれ、
  git がフックを実行するシェルから解決できず毎回「pre-commit not found」になる。
  `scripts/install_hooks.py` が導入直後に相対パスへ書き換えることで回避している。
- `pre_commit autoupdate` は設定ファイルを cp932 で読むため、日本語コメント入りの設定では失敗する。
  実害はないので使わない。部品の版を上げたいときは `requirements-dev.txt` の `pre-commit-hooks==` を書き換えて入れ直す。
- フック定義の `entry` はシェル的に分解されるため、Windows パスは内側を二重引用符で囲んで書く。

新しい案件では、リポジトリより上の階層に日本語やスペースを入れないほうが安全。

### 手順書

ユーザー自身が動作を確かめるための手順は
`01_題材_トリアージAI\04_動作確認\手順_git化とコミット前テスト.html` にある。

## 9. 簡易RAG（2026-09-06）

回答案の生成に、似た過去チケット（30件・正解セット由来）とナレッジ記事（17件）を埋め込み検索で拾い、
番号付きの根拠として渡す。根拠に無い電話番号・URL・金額・日付が回答に出たら致命注記（再試行1回）。
仕様は `02_要件定義\簡易RAG_仕様.md`、限界の整理は `00_共通_運用と学習資料\RAGの範囲と限界メモ.md`。

| 場所 | 役割 |
|---|---|
| `app/services/retrieval_service.py` | 検索係。第3期-2 から読み元は DB。文書の本文ハッシュを保存済みの埋め込みと比べ、違う分だけ埋め込み（OpenAI text-embedding-3-small）を作って保存し、DB（pgvector の余弦距離）が上位k件を返す |
| `app/core/similarity.py` `app/core/grounding.py` | 純粋ロジック（類似度／根拠照合）。単体テストの対象。第3期-2 から類似度の計算は DB が行い、`similarity.py` は単体テストの代役（`tests/fakes.py`）だけが使う |
| `db/seed/past_tickets.json` `knowledge_articles.json` | 検索対象データの元。移行スクリプトが DB に入れる（第3期-2 までは `app/data` にあり、実行時に直接読んでいた）。`embeddings_cache.json` は git 対象外 |
| `app/services/context_enrichment_service.py` | 収集係。`RETRIEVAL_MODE=local`（既定）なら検索係、`mcp` なら従来の外部MCP |
| `app/prompts/task_prompts.py: build_evidence` | 検索結果を「[T07] 類似度0.71 …」の形に整形。結果の `sources` もここで作る |
| `app/agents/quality_evaluator_agent.py` | 回答案の評価に根拠照合を追加（`sources.text`＋問合せ文に無い具体情報→致命・修正可能） |
| `.env` の `RETRIEVAL_MODE` `RETRIEVAL_TOP_K` `RETRIEVAL_MIN_SIMILARITY` | 既定 local／3件／0.40（2026-09-06 第2期-2 の動作確認で 0.35 から引き上げ。経緯は 04_動作確認 の RAG 手順書） |

検索だけ試す：`.venv\Scripts\python.exe demo_triage.py --search "問合せ文"`（LLM を呼ばない・数秒）

## 10. Bedrock 載せ替え（2026-09-14・第2期-4）

分類だけを OpenAI から Amazon Bedrock の Claude に差し替えられるようにした。`.env` の `CLASSIFICATION_PROVIDER=bedrock` で切り替わり、
緊急度・感情・回答案・品質評価は従来どおり OpenAI を使う。手順書は `04_動作確認\動作確認_第2期_Bedrock_手順と結果.html`、
精度の比較表は `03_評価_正解セット\答え合わせ_第3回_OpenAI対Bedrock.md`（スクリプトが生成）。

### 差し替え箇所

| 場所 | 役割 |
|---|---|
| `app/core/config.py` | `CLASSIFICATION_PROVIDER`（openai／bedrock）、`BEDROCK_MODEL_ID`、`BEDROCK_REGION`、`BEDROCK_MAX_TOKENS` を追加 |
| `app/services/bedrock_service.py` | 新規。Bedrock の Claude を呼ぶ係。OpenAI 経路と同じ分類プロンプト（`ClassificationPromptTemplate`）を system／user の文字列に展開し、応答本文から JSON を取り出す |
| `app/agents/task_executor_agent.py` | 分類の冒頭に分岐を1つ追加。`bedrock` なら bedrock_service を呼び、以降のカテゴリ検査・信頼度の丸めは共通。使ったモデルと消費トークンを `TaskResult.model_used` `tokens_used` に載せる |
| `scripts/compare_classification.py` | 新規。正解セット30件を流して一致率・時間・費用を JSON に保存し、`--report` で比較表（md）を生成 |
| `demo_triage.py` | 実行ログの冒頭に分類の呼び先とモデル名を1行出す |
| `requirements.txt` `.env.example` | `anthropic[bedrock]==1.5.0`（boto3 同梱）と設定項目の説明 |

司令塔（orchestrator）・LangGraph の経路・評価器は触っていない。Bedrock 側が失敗したときの振る舞いも OpenAI 経路と同じで、
例外を握ってルールベースのフォールバック（`reasoning` に「フォールバック」）に落ちる。

### 認証

| 項目 | 内容 |
|---|---|
| アカウント | 自分の AWS アカウント（学習用の別名アドレス。公開資料には書かない）。KnowledgeBases・Agents・Provisioned Throughput は使わない |
| 資格情報 | IAM ユーザーのアクセスキー（`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`）。`.env` に置けば `load_dotenv` で環境変数に入り、SDK が拾う。AWS CLI の `aws configure` で `~/.aws` に置いてもよい。ルートユーザーのキーは作らない |
| 権限 | 新エンドポイント（bedrock-mantle）の `bedrock-mantle:CreateInference`。学習用途なら管理ポリシー `AmazonBedrockFullAccess` で足りるかを先に試す（新エンドポイントの権限を含むかは**未確認**） |
| モデルアクセス | AWS コンソール → Bedrock → Model access で Anthropic モデルを有効化。Sonnet 5・Haiku 4.5・Opus 4.8 は全顧客に開放、Opus 5 はアクセス条件あり（公式ページ「Access」節） |
| リージョン | 東京 `ap-northeast-1`（グローバル経路。料金の上乗せなし）。接続先は `https://bedrock-mantle.ap-northeast-1.api.aws/anthropic` |
| SDK | `anthropic` 1.5.0 の `AsyncAnthropicBedrockMantle`。`anthropic.` 接頭辞つきモデルID（例 `anthropic.claude-opus-5`）を渡す。旧方式（`AnthropicBedrock`＝InvokeModel・ARN 形式のID）は使わない |

資格情報が無い状態で流すと `Could not resolve AWS credentials from session` のエラーがログに出て、分類はフォールバックに落ちる
（`04_動作確認\実行ログ\分類比較_資格情報なし確認_20260914_030409.json` に実例）。

### コスト（2026-09-14 時点の公表単価。USD／100万トークン。Bedrock グローバル経路は Anthropic 直販と同額、リージョン固定は +10%）

| モデル | 入力 | 出力 | 30件の見積もり（入力 約1,400トークン／件・出力 約70トークン／件） |
|---|---|---|---|
| gpt-3.5-turbo（2026-11-25 まで実際に使われていたモデル・下記の発見を参照） | $0.50 | $1.50 | $0.024 ≈ 3.7円（実測） |
| gpt-4o-mini | $0.15 | $0.60 | $0.007 ≈ 1.0円（実測） |
| anthropic.claude-haiku-4-5 | $1 | $5 | 約 $0.05 ≈ 8円 |
| anthropic.claude-sonnet-5 | $2 | $10 | 約 $0.10 ≈ 15円 |
| anthropic.claude-opus-5（既定） | $5 | $25 | 約 $0.26 ≈ 40円 |

Claude 4.7 以降はトークナイザが変わり同じ文で約3割トークンが増える。上の見積もりはその分を含めた概算。実測は応答の `usage` から取れる
（比較スクリプトが JSON に記録する）。単価は `scripts/compare_classification.py` 冒頭の `PRICE_USD_PER_MTOK` に置き、変わったらそこを直す。

### 制約（OpenAI 経路との違い）

| 項目 | OpenAI 経路 | Bedrock 経路 | 影響 |
|---|---|---|---|
| 出力形式の強制 | JSON モード | 無し（構造化出力は Bedrock 非対応）。指示文＋本文からの取り出し | 取り出し失敗はフォールバックに落ちる。テストで3形式（素のJSON／コードフェンス／前後に文章）を確認済み |
| temperature | 0.0 固定 | 渡せない（Claude 5 系は 400 エラー） | 同じ入力で判定が揺れ得る。比較では2回流して確かめる |
| 思考（thinking） | 無し | Opus 5 は既定で適応的に思考する。思考分も出力トークンに数えるため `BEDROCK_MAX_TOKENS` は 2048 | 費用と時間が OpenAI より増える |
| 認証 | API キー1本 | AWS の資格情報＋IAM 権限＋モデルアクセスの有効化 | 準備が3段階。手順書 02 節 |
| 使えない機能 | — | Batches API・構造化出力・Files API・サーバー側ツール・Managed Agents | 本題材では未使用のため影響なし |
| 再試行 | 自前（指数バックオフ） | SDK 既定（2回） | — |

### 精度の比較（2026-09-14 時点。Bedrock 側は AWS 資格情報を置いてから実行）

| 呼び先：モデル | 一致 | 平均秒/件 | 30件の費用 |
|---|---|---|---|
| OpenAI：gpt-3.5-turbo | 30/30 | 1.9 | $0.024 |
| OpenAI：gpt-4o-mini | 29/30（T21 操作研修 → other） | 1.5 | $0.007 |
| Bedrock：anthropic.claude-opus-5 | 未実行（手順書 03 節のコマンドで埋まる） | — | — |

### 発見：LangChain 経路の実モデルは gpt-3.5-turbo だった（バックログ No.71・2026-11-25 修正済み）

`.env` の `OPENAI_MODEL=gpt-4o-mini` は `settings.OPENAI_MODEL` に読まれるが、LangChain 経路（`langchain_service.py`）は
`app/core/quality_config.py` の `OPENAI_CONFIG["model"]`（`gpt-3.5-turbo` 固定）を使っており、`.env` の値は効いていない。
2026-09-14 に直接呼んで確認したところ、返ってきたモデル名は `gpt-3.5-turbo-0125` だった。第1期・第2期の資料で「gpt-4o-mini」と書いた
結果は、実際には gpt-3.5-turbo の結果である（Dify 再現だけは DSL で gpt-4o-mini を明示していたため gpt-4o-mini）。
比較表には両方のモデルを並べた。直すなら `OPENAI_CONFIG["model"]` を `settings.OPENAI_MODEL` から取るように変え、緊急度・感情・回答案の
回帰確認をしてから切り替える（このセッションでは差し替え対象を分類に限るため未修正）。

**2026-11-25 修正（No.71）**：`OPENAI_CONFIG` から `model` を外し、モデル名の出どころを `settings.OPENAI_MODEL`（`.env` の `OPENAI_MODEL`）の1つにした。
`langchain_service.py` は ChatOpenAI の生成を `_make_llm()` の1か所にまとめてそこから読み、直接呼び出し経路（`openai_service.py`）も同じ値を使う。
`scripts/compare_classification.py --openai-model` と `demo_triage.py` の表示も `settings.OPENAI_MODEL` に揃えた。単体テスト3件を追加（`tests/test_openai_model_setting.py`）。
修正後に ChatOpenAI を直接呼んで `response_metadata.model_name` を読むと `gpt-4o-mini-2024-07-18` が返った。
回帰確認（分類30件・既定3件・回答案12件の修正前後）は `04_動作確認\動作確認_第2期_実モデル是正_手順と結果.html`。

### 2026-11-29 分類定義の裁定（No.73）と gpt-3.5-turbo の廃止

第3回で外れていた T21（操作研修の照会）・T25（請求書の宛名変更）の行き先をユーザーが裁定し、正解ラベルは変えずに定義文を直した。
`task_prompts.py` の分類定義：billing は「金額・明細の内容・支払い・返金・不服」に絞り、宛名変更は billing ではないと明記。account_procedure に「請求書に載る社名・宛名など登録情報の変更」、
how_to に「研修・資料・アプリの有無の照会（有償でも可）」、other に「見積もり・申込・購入の依頼」を追加。正解セット2冊の定義シートには境界ルール4・5として同じ内容を書いた。
再測定（`03_評価_正解セット/答え合わせ_第4回_定義修正後.md`）：gpt-4o-mini 30/30、Claude Opus 5 30/30、Sonnet 5 30/30、Haiku 4.5 29/30（T21）。
Sonnet 5 は最初の2回、応答 JSON の末尾カンマ（`..., }`）による取り出し失敗で 26/30 だったため、`bedrock_service.parse_json_block` が末尾カンマを許すように直し（テスト1件追加）、流し直して 30/30。
gpt-3.5-turbo は 2026-11-29 時点で OpenAI 側が廃止しており（404）、再測定できない。`config.py` の既定値も gpt-4o-mini に変えた（No.76。`.env` に `OPENAI_MODEL` が無い環境でも廃止モデルを呼ばない。テスト1件追加）。

### 追記（2026-11-21）：Bedrock は上限 0 で呼べず、Claude API 直結の経路を追加

AWS サポートの回答（2026-11-06）は「上限緩和は不可、利用実績を重ねて再申請を」。Service Quotas を3リージョン分読み、Nova・Jamba・GPT-5.6・Claude を
プレイグラウンドで試したが、このアカウントで Bedrock から呼べるモデルは無かった（経緯は手順書 02節の注記）。

そこで `CLASSIFICATION_PROVIDER=anthropic` を追加した。`app/services/bedrock_service.py` の `ClaudeApiService` が `BedrockService` を継承し、
接続口（`AsyncAnthropic`・API キー `ANTHROPIC_API_KEY`）とモデルID（接頭辞なしの `claude-opus-5`、設定は `ANTHROPIC_MODEL_ID`）だけを差し替える。
プロンプトの展開・JSON の取り出し・エラー処理は Bedrock 版と同じコードを通るので、Claude API で流せば Bedrock 用コードの認証以外を実地で確かめられる。
比較スクリプトは `--provider anthropic` に対応（手順書 07節）。単体テストは計66件（2026-11-25 の No.71 で69件、2026-11-29 の No.73 で70件、No.76 で71件）。

コミット前チェックの注意：2026-11-21 時点で、外部の整形チェック（巨大ファイル・JSON/YAML・行末空白など）が Windows のアプリケーション制御ポリシーに
ブロックされて失敗していた（WinError 4551）。2026-11-25 に原因を特定して解消した（起動用 exe が止められていた。呼び方の変更は 8章）。

## 11. 評価の見直し（2026-12-02・第2期-5-3・No.64・65・72・74・75）

実モデル是正の回帰（`04_動作確認\動作確認_第2期_実モデル是正_手順と結果.html` 04・05節）を「修正前」の基準にして、評価の設計を5点直した。
合否の規則（`verdict.py`）と根拠照合（`grounding.py`）は変えていない。設計の決定（ユーザー確認済み）・動かし方・修正前後の表は
`04_動作確認\動作確認_第2期_評価見直し_手順と結果.html`。

### 分析の受け渡し（新設）

司令塔（`orchestrator.py`・`langgraph_workflow.py`）は分析を「分類 → 緊急度 → 感情 → 回答案」の順に回し（回答案は要求順にかかわらず最後）、
済んだ分析の `result` を `analysis_results` という辞書に溜めて次の Task.context に入れる。実行係は TaskResult.metadata に同じ辞書を写し、
評価器がそこから読む。回答案だけを頼んだとき（`--types response_generation`）は辞書が空で、期待トーンは既定の professional・手順は不要になる。

補足：この受け渡しを作るまで、感情ラベルはコードのどこからも参照されていなかった（感情タスク自身の生成・検証と、その評価だけ。コミット 4605109 時点で確認）。
つまり感情は「測って結果に載せるだけ」の項目だったが、今回から回答案の期待トーンを決める入力になった。緊急度には今後も使わない（緊急度は SLA 表と4つの事実だけで決める。感情を足すと No.20 で退けた二重計上に戻る）。

| No | 何を | どこで | テスト |
|---|---|---|---|
| 64 | 回答案の期待トーンを感情ラベルから2値で決める（negative／very_negative → empathetic、それ以外と未実行 → professional）。回答案プロンプトにも同じ期待トーンを渡し（要件1を「期待トーンに従う。professional は冒頭の謝罪・共感文を入れない」に）、結果に `expected_tone` を載せる。不一致は致命 → 軽微。感情未実行は軽微の参考に残す | `quality_config.expected_tone_for`・`TONE_BY_SENTIMENT`、`task_prompts.py`、`task_executor_agent._execute_response_generation`、`quality_evaluator_agent._evaluate_response_generation`、`demo_triage.py` の表示 | `test_expected_tone.py`（13）・`test_orchestrator_handoff.py`（3） |
| 65 | 手順（steps）が必須なのは分類が how_to・tech_trouble のときだけ。分類未実行は不要 | `quality_config` の `steps_required_categories`、評価器の steps チェック | `test_evaluator_steps.py`（8） |
| 72 | 分類・緊急度・感情の再試行でも「前回の結果への指摘（必ず直すこと）」を context_info 末尾に連結（回答案と同じ形。分類は OpenAI・Bedrock・直接呼び出しの3経路とも） | `task_executor_agent._feedback_text`（共通化） | `test_executor_feedback.py`（8） |
| 74 | ルールベースのフォールバック分類の返す名前を新6区分に写像（tech_trouble／billing／feedback／other） | `task_executor_agent._fallback_classification` | `test_fallback_classification.py`（5） |
| 75 | 感情のラベルとスコアの一貫性を規則（`SENTIMENT_LABEL_RANGES` の区間）で判定し、LLM の採点に掛けない。区間外は致命×修正可能 | `quality_evaluator_agent._evaluate_sentiment` | `test_evaluator_sentiment.py`（3） |

コミットは番号ごと：`50391ab`（74）／`326b001`（75）／`2cbfbce`（72）／`0af0fdf`（64）／`f1766ba`（65）。単体テストは 71 → 111 件。

### 回帰（gpt-4o-mini・2026-12-02）

| 対象 | 修正前 | 修正後 |
|---|---|---|
| 回答案＋評価 12件（3分析で流す） | ok 11/12、トーン不一致 1（会議室の予約）、手順欠落 0、再試行 0 | ok 12/12、トーン不一致 0（軽微としても0）、手順欠落 0（電話窓口は手順0件のまま ok）、再試行 0。期待トーン empathetic 3件／professional 9件 |
| 既定3件 | エクスポートの感情に「neutral と 0.0 は不整合」の致命注記 | 3件×4分析すべて ok。professional の回答案は冒頭の謝罪・共感文が無くなった |
| 分類30件 | 30/30 | 30/30（フォールバック 0・1.1円） |

新しく見えたもの：会議室の予約で分類の一貫性評価（LLM 採点）が「other と理由文は不整合」の致命注記を付けた（疑問 No.17）。緊急度の一貫性評価は level も score も表と固定値から決まるため不要の見込み（疑問 No.16）。
感情の答え合わせの自動化は No.78 に切り出した。

## 12. 開発衛生の最小セット（2026-12-10・第3期-0・No.82・61）

第3期（画面→データ層→書き戻し）に入る前の足場として、「AI へのルール」「検査」「CI」を足した。AI の処理と API の振る舞いは変えていない。手順と結果表は `..\04_動作確認\動作確認_第3期_開発衛生_手順と結果.html`。

| 置き場所 | 役割 |
|---|---|
| `AGENTS.md` | AI コーディングエージェントへの作業指示（コードの書き方・既存 API は互換を保つ約束・テストの約束・秘密情報と入力してよい情報・AI が触る範囲と人のレビューゲート・必須の検証コマンド）。`CLAUDE.md` は参照のみ |
| `pyproject.toml` | ruff の設定。規則 E・W・F・I・B、行長 120、既存の長い行（E501）は除外 |
| `.pre-commit-config.yaml` | 8章の衛生チェックに ruff check（自動修正つき）と ruff format を追加。コミットのたびに走る |
| `.github\workflows\ci.yml` | GitHub Actions。push と pull_request で ruff → pytest → pip-audit → bandit（-ll）→ gitleaks の5段。LLM は呼ばない |
| `docs\SECURITY_POLICY.md` | 脆弱性対応の基準：重大度4段と期限（Critical 7日／High 30日／Medium 90日／Low 定期）、混入時の手順、記録の型、対応の記録 |
| `docs\pip-audit-exceptions.txt` | pip-audit の保留リスト（2027-01-02 の版上げ第1弾で 33件→16件。langchain 系 12件は期限 2027-02-08、修正版の無い orjson 4件は 2027-02-09。理由つき）。CI はここにある ID だけ除外し、新しい脆弱性は止める |
| `Dockerfile` | 専用ユーザー appuser（UID 10001）で実行（非 root） |

### 導入時の実測（2026-12-10）

| 検査 | 導入前 | 導入後 |
|---|---|---|
| ruff（E・W・F・I・B・行長120） | 421件（E501 329／I001 46／F401 15／F541 12 ほか） | 0件。自動修正と整形 47ファイル、手修正 7箇所（未使用変数3・`raise from` 2・`zip(strict=False)` 2） |
| bandit -ll | High 1（`retrieval_service.py` の sha1） | 0件（`usedforsecurity=False` を明示。キャッシュ鍵で暗号用途ではない） |
| pip-audit | 29件（starlette 7・langchain 系 21・python-dotenv 1） | 保留リスト適用で 0件。版上げは No.83 |
| pytest | 111件 PASS | 111件 PASS（`.env` 無しでも PASS） |

手元で全部流す：`.venv\Scripts\python.exe -m pre_commit run --all-files`（ruff・衛生8本・pytest）。pip-audit と bandit は手順書 05節のコマンド。gitleaks は Actions 側だけ（手元の exe は Windows のアプリケーション制御で止まる可能性があるため入れない）。
GitHub のリポジトリ作成・リモート登録・初回 push・ブランチ保護はユーザーが行う（手順書 03・04節）。2026-12-11 に push し、run #2 以降で CI の5段が緑。

### 公開に伴う対応（2026-12-11〜12）

リポジトリを公開にしたため、コミットの名義を GitHub ID（kf-555）と匿名アドレス（`<ID>+kf-555@users.noreply.github.com`）に統一し、過去の履歴も git-filter-repo で書き換えた（投稿者のメールと名前、README 本文のメールアドレス）。コミット ID は全件変わっている。GitHub 側では両アカウントの「Keep my email addresses private」「Block command line pushes that expose my email」を有効にしてある。経緯と ID の対応表は手順書 09節。

## 13. UI 簡易画面と監査ログ（2026-12-13・第3期-1・No.79・37）

担当者（オペレーター・確認役の上司）が、届いた問合せ文を貼り付けて分析し、分類・緊急度・感情・根拠・回答案・評価器の注記を1画面で確認して、承認／差し戻しを記録する画面。顧客向けではなく、承認は顧客への送信ではない（AGENTS.md 1章）。第3期-2 で DB、第3期-3 でモック CRM への書き戻しに差し替える前提で、書き先を1関数に閉じ込めている。

| 場所 | 役割 |
|---|---|
| `app/static/index.html` | 画面本体（HTML＋JS 1枚。テンプレートエンジン無し・依存追加なし）。5区画：受信した問合せ（第3期-2 までは貼り付けで代用）／AI の結果／根拠／回答案（編集可）／判定 |
| `app/main.py` の `/ui` | `FileResponse` で上のファイルを配信するだけ |
| `app/routers/analysis.py` | `/v1/analysis` が要求ボディの件名・本文・メールを司令塔へ渡す（No.37）。`quality` を応答に追加。`/v1/analysis/{id}/decision` が判定を受ける |
| `app/core/audit_log.py` | `build_decision_record()` が1件分の dict を作り、`append_decision()` が保存係に渡して記録する（第3期-2 から DB）。**書き先の差し替えはこの関数だけを変える** |
| DB の `audit_decisions` 表 | 監査ログ（第3期-1 では `logs/audit_log.jsonl`。過去のファイルは DB に取り込まず残している。対応する会話ログが無く外部キーを満たせないため）。1件＝recorded_at・analysis_id（司令塔の orchestration_id＝相関ID）・decision（approved／rejected）・reason・category_hash・response_hash（編集後の回答案の SHA-256）・edited。原文は残さない |
| `tests/test_analysis_router.py` `tests/test_decision_and_ui.py` | 入口と判定の単体テスト（9件。司令塔は代役、LLM は呼ばない） |

判定の意味：承認＝この結果（編集後の回答案を含む）を業務の判断として採用した記録。差し戻し（理由1行必須）＝AI の結果が業務上不適切だった記録で、精度改善（正解セット追加候補）の材料。再分析は「分析する」を押し直す。
画面で防げないこと：担当者が違和感に気づかず差し戻さない、無判定で画面を閉じる。対策は致命注記の赤字表示と承認の明示クリックの2点のみ。手順書と結果表は `..\04_動作確認\動作確認_第3期_UI簡易画面_手順と結果.html`。

## 14. データ層（2026-12-17・第3期-2・No.80）

検索対象データ・埋め込み・監査ログ・会話ログを、JSON／jsonl ファイルからローカル Docker の PostgreSQL 16（pgvector）に移した。AI の処理（agents・prompts・評価器）は変えていない。設計の決定（PM 承認済み）は `docs\データ層_設計メモ.md`、手順と結果表は `..\04_動作確認\動作確認_第3期_データ層_手順と結果.html`。

| 場所 | 役割 |
|---|---|
| `docker-compose.yml` | PostgreSQL 16＋pgvector を1つ立てる。ポートは 127.0.0.1 だけに開ける。パスワードは `.env` から読む |
| `db/migrations/001_init.sql`（対の `.down.sql`） | スキーマ。5表（`past_tickets`／`knowledge_articles`／`embeddings`／`conversation_logs`／`audit_decisions`）、制約、ビュー `audit_decisions_latest`、アプリ用ロールの権限 |
| `db/seed/` | 移行の元データ。実行時は読まない |
| `scripts/migrate_json_to_db.py` | アプリ用ロールの作成、未適用のスキーマ変更の適用（`schema_migrations` 表に記録）、seed と埋め込みキャッシュの投入。全部で1つのトランザクション。何度流しても同じ結果 |
| `scripts/verify_search_regression.py` | 回帰確認。改修前の基準値（30件）と DB の検索結果を突き合わせ、`--explain` で実行計画も取る |
| `app/services/db_store.py` | 保存係。SQL を持つ唯一のファイル。値はすべてパラメータ渡し、接続は処理1回ごとに開いて閉じる |
| `tests/fakes.py` | 保存係の代役（メモリ上）。`tests/`（コミット前チェックと CI の2段目）はこれだけを使い、DB なしで通る |
| `tests_db/test_search_sql.py` | 本物の DB を使う検索 SQL の確認（9件）。偽の埋め込みを専用のモデル名で入れ、DB の検索結果と純粋ロジックの結果を突き合わせる。既定の pytest には含めない |
| `scripts/verify_db_rules.py` | 権限・制約・入口の19項目を本物の DB で確かめる |
| `.github/workflows/ci.yml` の6段目 | docker compose で DB を立て、移行（2回）・`verify_db_rules.py`・`pytest tests_db` を流す。パスワードはその場で作る使い捨ての値 |
| `.env` の `DB_HOST` `DB_PORT` `DB_NAME` `DB_OWNER_PASSWORD` `DB_APP_PASSWORD` `DB_TIMEOUT_SECONDS` | 接続先とパスワード。所有者（`triage_owner`）は移行スクリプトだけ、API はアプリ用（`triage_app`）で接続する |

### 起動から確認まで

```
docker compose up -d db
.venv\Scripts\python.exe scripts\migrate_json_to_db.py
.venv\Scripts\python.exe scripts\verify_search_regression.py --explain
.venv\Scripts\python.exe scripts\verify_db_rules.py
.venv\Scripts\python.exe -m pytest tests_db -q
```

### 決めたこと（要点）

| 項目 | 内容 |
|---|---|
| ドライバ | pg8000（純 Python）。psycopg の binary 版は同梱 DLL が Windows のアプリケーション制御に止められ、この PC では読み込めなかった |
| 検索 | pgvector の余弦距離演算子（`<=>`）で上位k件。索引なし（47件の全件走査で厳密）。1回の検索で発行する SQL はチケット用と記事用の2本 |
| 埋め込みの作り直し | 本文（件名＋本文）の SHA-1 が変わった文書だけ。モデル名を変えたら全件 |
| 監査ログ | 追記のみ。アプリ用ロールは更新・削除ができない。同じ ID への判定は全件残し、最新は `audit_decisions_latest` |
| 会話ログ | 分析1回につき1件。件名・本文は原文、メールアドレスは持たない。実データを入れる場合の条件は保持90日（削除の仕組みは未実装） |
| DB が止まっているとき | 検索は空を返して続行。分析は LLM を呼ぶ前に 503。判定は 503 |

単体テストは 120 → 137 件（保存係を代役にした検索・判定・会話ログ、スクリプトの DB を使わない部分）。別に、DB を使う検索 SQL の確認が 9 件（`tests_db`）。

検索 SQL は、全部 0 のベクトルとの余弦距離（pgvector は NaN を返す）を類似度 0 として扱う。直さないと NaN が下限 0.40 を通り抜ける（PostgreSQL は NaN をどの数より大きいと扱う）。本物の埋め込みでは起きないが、`tests_db` の最初の実行で見つかった（2026-12-17）。

## 15. 書き戻し（2026-12-26・第3期-3・No.81）

担当者が画面で承認した結果（分類・緊急度・編集後の回答案）を、外部の CRM に1件書き込み、その結果を DB に残す。相手はモックの CRM API（別プロセス）。AI の処理（agents・prompts・評価器）は変えていない。設計の決定（PM 承認済み）は `docs\書き戻し_設計メモ.md`、手順と結果表は `..\04_動作確認\動作確認_第3期_書き戻し_手順と結果.html`。

```mermaid
flowchart LR
  UI["画面 /ui<br>問合せ番号を入力して承認"] --> DEC["/decision"]
  DEC -->|"1つのトランザクション"| AUD[("audit_decisions<br>判定・ハッシュのみ")]
  DEC -->|"同上"| WB[("crm_writebacks<br>送る予定と送信の状態")]
  DEC -->|"HTTP 1回・待ち3秒"| CRM["モック CRM<br>問合せ番号につき1件"]
  CRM -->|"成功／失敗"| WB
  RS["再送スクリプト"] -->|"同じ冪等キー"| CRM
  RC["突き合わせスクリプト"] -.->|"読む"| AUD
  RC -.-> WB
  RC -.-> CRM
```

| 場所 | 役割 |
|---|---|
| `db/migrations/002_crm_writebacks.sql`（対の `.down.sql`） | 表 `crm_writebacks`（書き戻しの記録）と、`conversation_logs.ticket_id`（問合せ番号）の追加。アプリ用ロールは参照・追加・更新のみ |
| `app/core/crm_writeback.py` | 書き戻しの規則（判定1件から何を送るか、あるべき CRM の状態、突き合わせの不一致5区分）。DB も HTTP も使わない |
| `app/core/audit_log.py` の `record_decision()` | 監査ログへの追加と、書き戻しの記録の追加を1回で行う。**書き先の差し替えはこの関数だけを変える**（従来の `append_decision()` は監査ログだけを残す呼び出し口として残る） |
| `app/services/crm_client.py` | CRM への送信係。HTTP はこのファイルだけ。送信は1回、失敗しても例外を上げず結果で返す |
| `app/services/db_store.py` | 書き戻しの SQL を追加（SQL を持つ唯一のファイルのまま） |
| `app/static/index.html` | 「問合せ番号」の入力欄（必須）と、書き戻しの結果の表示。承認後に差し戻しへ訂正できる |
| `scripts/mock_crm.py` | モックの CRM API。API キー認証・冪等キー・問合せ番号につき1件・取り消し・障害の再現 |
| `scripts/resend_crm_writebacks.py` | CRM に届いていない書き戻しの再送（`--dry-run` で対象だけ表示） |
| `scripts/reconcile_crm_writebacks.py` | 監査ログ・書き戻しの記録・CRM 側の記録の突き合わせ。`--ticket 番号` で問合せ1件の履歴 |
| `scripts/verify_crm_writeback.py` | 本物の DB とモック CRM を通す確認（36項目）。モック CRM は自分で起動する |
| `tests_db/test_writeback_sql.py` | 書き戻しの SQL の確認（4件。本物の DB と代役の結果を突き合わせる） |
| `.env` の `CRM_WRITEBACK_URL` `CRM_WRITEBACK_API_KEY` `CRM_WRITEBACK_TIMEOUT_SECONDS` | 接続先・キー・待ち時間。モック CRM も同じ `.env` からキーを読む |

### 起動から確認まで

```
docker compose up -d db
.venv\Scripts\python.exe scripts\migrate_json_to_db.py
.venv\Scripts\python.exe -m uvicorn scripts.mock_crm:app --host 127.0.0.1 --port 8090    （別のターミナル。モック CRM）
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080            （別のターミナル。API と画面）
.venv\Scripts\python.exe scripts\reconcile_crm_writebacks.py
.venv\Scripts\python.exe scripts\resend_crm_writebacks.py
.venv\Scripts\python.exe scripts\verify_crm_writeback.py
```

### 決めたこと（要点）

| 項目 | 内容 |
|---|---|
| 書き込む内容 | 問合せ番号・analysis_id・分類・緊急度・編集後の回答案（原文）・承認日時。監査ログはハッシュだけ、CRM は原文 |
| CRM 側の鍵 | 問合せ番号（`ticket_id`）。問合せにつき1件。再分析の承認は同じ1件を上書きする |
| 差し戻し | 初回の差し戻しは送らない。承認を差し戻しに訂正したときだけ「取り消し」を送る（CRM の記録は消さない） |
| CRM に届かないとき | 判定は記録済みとして 200。書き戻しだけ「失敗（再送待ち）」で残す。自動の再試行はしない |
| 二重送信の防止 | 冪等キー（`analysis_id:判定のid`）。応答だけ失われたあとに再送しても CRM の記録は増えない |
| 原文の扱い | 送信内容は、送信に成功するまでの間だけ DB に持つ（再送のため）。送信済みになったら消す |
| 問合せ番号が不明 | 0 を「不明」とする。この列を足す前の分析と、番号なしで呼ばれた分析。承認しても CRM には送らない |

単体テストは 137 → 201 件（書き戻しの規則18・送信係12・モック CRM 12・入口17・スクリプト5）。DB を使う確認は `tests_db` が 9 → 13 件、`verify_db_rules.py` が 19 → 20 項目、新設の `verify_crm_writeback.py` が 36 項目。CI は6段目にこの確認を足した。
