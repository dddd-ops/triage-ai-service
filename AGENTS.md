<!-- リポジトリ直下の AGENTS.md（AI コーディングエージェント向けの作業指示。ツール横断の正本）。雛形は PJ立ち上げキット REPO-04（02_標準_PJ立ち上げキット\02_テンプレ資料\リポジトリ側\AGENTS_テンプレ.md）。ツール固有ファイル（CLAUDE.md）には本ファイルへの参照だけを書く -->
# AGENTS.md：ai-service（問合せトリアージ AI）

本ファイルは AI コーディングエージェントへの作業指示である。進め方の規定（`C:\ai_lab\CLAUDE.md`：壁打ち→要件→最小設計→実装→テストの順、手順書を残す、深掘りは疑問シートへ）はそちらに任せ、本ファイルは **コードの書き方・変更とテストの約束・秘密情報・AI が触る範囲** に限る。本ファイル・README・コードの記述が食い違うと気づいたら、どちらかを選ばずに作業を止めて質問する。改版は人（ユーザー＝PM）が行う。

## 1. 目的と範囲
- プロダクト：顧客からの問合せ文を受け取り、カテゴリ・緊急度・感情・回答案を構造化して返す API サービス（FastAPI＋LangGraph）
- 目的：AI 部分を最小構成で動かし、正解セット（30件）で測り、評価器と回帰ゲートを通す骨格を実案件の実績にする。第3期は「業務システム連携型」1本（画面→データ層→モック CRM への書き戻しと監査ログ）
- システムが代わりに行わない判断：顧客への最終回答の送信、SLA の確定、返金・契約の判断。回答案は人が承認してから使う
- 対象外：音声 AI、マルチエージェント構成の再現、Bedrock Knowledge Bases、品質検知、Dify。これらに触れる依頼は着手前に確認する

## 2. フォルダの意味と依存の方向
```
app/routers → app/agents → app/services → 外部（LLM・MCP・DB・CRM）
                 ↓
            app/models（入出力の型）・app/prompts（指示文）・app/core（設定・ログ・規則判定）
app/static/   担当者向けの画面（/ui で配信する静的 HTML）
db/migrations/ スキーマ変更（番号つき。対の .down.sql を必ず置く）
tests/        LLM・DB・外部 API を呼ばない単体テスト（pytest）
tests_db/     本物の DB（PostgreSQL＋pgvector）を使う SQL のテスト。LLM は呼ばない
scripts/      開発補助（フック導入・分類の比較・スキーマ適用と移行・モック CRM・書き戻しの再送と突き合わせ・verify_* の確認スクリプト）。本番には入れない
docs/         脆弱性対応の基準（SECURITY_POLICY.md）ほか運用文書
_旧ドキュメント参考/  旧システムの md。古く現状と食い違うので根拠にしない
```
依存は左から右へ一方向。`core` は `agents` も `services` も import しない（保存係・送信係は入口から渡す）。`routers` が `services` を import してよいのは、部品を組み立てて渡す箇所（`get_orchestrator`・`get_store`・`get_crm_client`）、承認のあとに送信の関数（`crm_client.deliver`）を1回呼ぶ箇所、部品が返す失敗の型を HTTP の応答に直す箇所だけ。処理の中身は `agents`・`core`・`services` に置き、`routers` に規則を書かない。詳細は `README_構成メモ.md` 2章・3章。

## 3. コードの書き方
| 項目 | 約束 |
|---|---|
| Python | 3.11 以上の文法（Dockerfile は 3.11、手元の `.venv` は 3.12）。`X \| None` と `Optional[X]` はどちらも可。既存ファイルの書き方に合わせ、ファイル内で混ぜない |
| 型ヒント | 関数の引数と戻り値には必ず付ける。Pydantic モデル（`app/models`）が入出力の契約 |
| docstring | 日本語。モジュール先頭に「何をするファイルか」、公開関数に「何を受けて何を返すか」。英語の既存 docstring は触った関数だけ日本語に直してよい |
| 命名 | 変数・関数は snake_case、クラスは PascalCase、定数は UPPER_SNAKE。設定値は `app/core/config.py` の `Settings` に集める |
| 例外とログ | 例外は握りつぶさない。捕まえたら `loguru` の `logger.error("...", error=str(e))` で内容を残し、呼び出し側へ失敗を返す。`except Exception` を書くときはコメントで理由を書く。ログに問合せ原文・API キー・個人情報を出さない |
| 整形と lint | `ruff format` と `ruff check`（規則は `pyproject.toml`）。指摘を消すために `# noqa` や除外を足すときは理由をコメントに書き、既存の除外（行長 E501 の既存分）を広げない |
| コメント | 「なぜそうしたか」を日本語で。修正日と背景（例：`2026-09-06 修正(M5)`）を書く既存の慣習に合わせる |

## 4. 変更の約束（既存 API は互換を保つ）
- 既存エンドポイント（`/health`、`/ui`、`/v1/analysis`、`/v1/analysis/autonomous`、`/v1/analysis/stats`、`/v1/analysis/{analysis_id}/decision`）の **応答項目は足してよいが消さない・名前を変えない・型を変えない**
- 振る舞い（判定の規則・閾値・戻り値の意味）を変えるときは、別エンドポイントか `/v2/...` を足し、旧経路は残す
- 旧経路を消すのは、呼び出し側（第3期-1 以降の画面）が新経路に切り替わったことを確認してから。削除は人の承認を得る
- プロンプト（`app/prompts`）・評価の閾値（`app/core/quality_config.py`）・分類の定義を変えたら、正解セットでの再評価（手動ゲート）を経ずに「完了」と言わない
- 依存ライブラリの追加・版上げは `requirements.txt` に版を固定して書き、理由を PR に書く。脆弱性対応の版上げは `docs/SECURITY_POLICY.md` の手順に従う

## 4-2. DB の約束
- アプリ（`app/`）で SQL を書くのは `app/services/db_store.py` だけ。値は必ずパラメータ（`%s`）で渡し、文字列の連結で SQL を組み立てない
- 例外は `scripts/` の移行・確認スクリプトと `tests_db/`（所有者ロールで動く開発補助）。SQL を持ってよいが、値はパラメータで渡す。文に値を入れるのは、パラメータで渡せないロールのパスワード設定（`scripts/migrate_json_to_db.py` の1か所）だけ
- スキーマ変更は `db/migrations/` に番号つきで足し、対の `.down.sql` を置く。適用済みのファイルは書き換えない。適用は `scripts/migrate_json_to_db.py`
- 監査ログ（`audit_decisions`）は追記のみ。アプリ用ロール（`triage_app`）の権限は「追加と参照」から広げない。状態を持つ情報は別の表に置く（例：`crm_writebacks`）
- アプリ用ロールに与える権限は、その表に必要な操作だけ。DELETE は与えない
- 既存の列は消さない・型を変えない。足す列には既定値を付け、既存の行と旧来の呼び出しが壊れないようにする
- 詳細は `docs/データ層_設計メモ.md`（DB の約束10項目）

## 4-3. 外部連携（書き戻し）の約束
- CRM への HTTP を書くのは `app/services/crm_client.py` だけ。何を送るかの規則は `app/core/crm_writeback.py`（DB も HTTP も使わない純粋ロジック）
- 判定（監査ログ）と「CRM に送るもの」（`crm_writebacks`）は同じトランザクションで残し、送信はその外で行う。CRM が失敗・停止しても判定は成功で返す
- 送信は1回・待ちは設定の秒数まで・自動の再試行なし。再送は `scripts/resend_crm_writebacks.py`、突き合わせは `scripts/reconcile_crm_writebacks.py`
- CRM 側の鍵は問合せ番号（`ticket_id`。0 は不明で送らない）。送信には冪等キーを付ける。記録は削除せず、訂正は取り消しを送る
- 送信内容（原文）は未送信の間だけ DB に持つ。失敗の文面・ログに原文と API キーを入れない
- 詳細は `docs/書き戻し_設計メモ.md`

## 5. テストの約束
| 層 | 置き場所と約束 |
|---|---|
| 単体（自動） | `tests/`。LLM・DB・外部 API を呼ばない（保存係と CRM は `tests/fakes.py` などの代役に差し替える）。1秒台で終わる。コミット前（pre-commit）と CI で全件実行。新しい規則判定・変換・入出力の型には必ず足す |
| DB を使う確認（自動） | `tests_db/`（SQL のテスト）と `scripts/verify_db_rules.py`・`scripts/verify_crm_writeback.py`。本物の DB を使い、LLM は呼ばない。CI の6段目で実行。手元では `docker compose up -d db` のあとに流す。確認用の行は自分で後始末する |
| 手動確認 | `test_manual.py`・`demo_triage.py`・`scripts/compare_classification.py`。実 LLM を呼ぶため自動テストに入れない（`pytest.ini` の `testpaths = tests` で除外） |
| 精度評価 | 正解セット（`..\03_評価_正解セット`）との答え合わせ。時間と API 料金がかかるため人がレビュー時に実行するゲート。結果は `..\04_動作確認` に手順と表で残す |
- テストを通すためにテストを弱める・削除する・`skip` を足すことはしない。壊れた理由を直すか、質問する
- LLM の出力に依存する値（文章・スコア）を固定値で assert しない。構造（項目の有無・型・範囲）を確かめる

## 6. 秘密情報と入力してよい情報
- 秘密情報（API キー・AWS 資格情報・トークン）はコード・ログ・テストデータ・PR 本文・チャットに書かない。`.env` の値を出力に含めず、`.env` に秘密の値を書き足さない。`.env.example` にはキー名と説明だけ
- AI（コーディングエージェント・LLM）に入力してよいのは、このリポジトリのコード・テストデータ（`app/data` の架空データ）・正解セット（架空の問合せ）。実顧客の問合せ原文・個人情報・契約金額は入力しない
- 混入に気づいたら、即時に鍵を無効化して再発行し、`docs/SECURITY_POLICY.md` の記録を残す。コミット前チェック（秘密鍵検出・`.env` ブロック）と CI（gitleaks）は二重の網であり、網があるから書いてよいわけではない

## 7. AI が触ってよい範囲と人のレビューゲート
| 範囲 | AI が行う | 人（PM）が行う |
|---|---|---|
| コード・テスト・文書の編集 | 行う。差分は作業ツリーに残す | レビューして `git commit` |
| git の書き込み（commit・push・branch・merge・リポジトリ作成） | **行わない**。コミット文案を提示するまで | 実行 |
| 依存の追加・版上げ、CI 定義・Dockerfile・pre-commit の変更 | 案を示し、理由を書く | 承認してから反映 |
| プロンプト・閾値・分類定義の変更 | 案と影響範囲を示す | 正解セットで再評価して採否を決める |
| 外部サービスへの送信を伴う実行（OpenAI・Claude API・Bedrock） | 指示があるときだけ。回数と概算費用を先に示す | 実行の可否 |
| `.env`・AWS 資格情報・GitHub の設定（ブランチ保護・Secrets） | 読まない・触らない | 設定 |

## 8. 必須の検証コマンド（すべて通るまで「完了」と言わない）
| 検証 | コマンド（リポジトリ直下で） | 合格の条件 |
|---|---|---|
| lint | `.venv\Scripts\python.exe -m ruff check .` | 指摘 0 件 |
| 整形 | `.venv\Scripts\python.exe -m ruff format --check .` | 差分 0 件 |
| 単体テスト | `.venv\Scripts\python.exe -m pytest tests -q` | 全件通過 |
| コミット前チェック一式 | `.venv\Scripts\python.exe -m pre_commit run --all-files` | 全件 Passed（追跡済みのファイルだけが対象。新規ファイルは上の3つで確かめる） |
| DB のテスト（DB・SQL・書き戻しに触れた変更） | `.venv\Scripts\python.exe -m pytest tests_db -q` | 全件通過 |
| DB の約束（同上） | `.venv\Scripts\python.exe scripts\verify_db_rules.py` | 全項目 合格 |
| 書き戻し（同上） | `.venv\Scripts\python.exe scripts\verify_crm_writeback.py` | 全項目 合格 |

CI（`.github/workflows/ci.yml`）は push と pull_request で ruff → pytest → pip-audit → bandit → gitleaks → DB（スキーマ適用・`pytest tests_db`・`verify_db_rules.py`・`verify_crm_writeback.py`）の6段を回す。手元で同じ結果になることを確かめてからコミット文案を出す。

## 更新の印
最終更新：2027-01-02（2章 routers が services を import してよい箇所、4-2 SQL を持ってよい場所の例外を、コードの実態に合わせて修正。PM の指示で AI が反映）
2026-12-30（第3期-1〜3 の反映：/ui・/decision、フォルダの追加、4-2 DB の約束、4-3 外部連携の約束、DB を使う確認、CI 6段。PM の指示で AI が反映）
初版：2026-12-10（第3期-0。更新は PM）
