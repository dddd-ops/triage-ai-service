-- 001_init：データ層の最初のスキーマ（第3期-2・2026-12-16・No.80）
-- 適用：scripts/migrate_json_to_db.py が所有者ロール（triage_owner）で実行し、schema_migrations に記録する。
-- 戻し方：001_init.down.sql（全表を消す。データも消える）。
-- 約束は docs/データ層_設計メモ.md 3章。制約は DB 側にも置き、アプリ側の検証だけに任せない（①）。
-- アプリ用ロール triage_app は移行スクリプトが先に作る（パスワードを SQL ファイルに書かないため）。

CREATE EXTENSION IF NOT EXISTS vector;

-- 過去チケット（検索対象。正解セット由来の30件）
CREATE TABLE past_tickets (
    id                    text PRIMARY KEY CHECK (id <> ''),
    title                 text NOT NULL CHECK (title <> ''),
    content               text NOT NULL CHECK (content <> ''),
    category              text NOT NULL CHECK (category IN
                              ('tech_trouble', 'billing', 'account_procedure', 'how_to', 'feedback', 'other')),
    urgency               text NOT NULL CHECK (urgency IN ('low', 'medium', 'high', 'critical')),
    customer_tier         text NOT NULL CHECK (customer_tier <> ''),
    resolution_summary    text NOT NULL CHECK (resolution_summary <> ''),
    resolution_time_hours double precision NOT NULL CHECK (resolution_time_hours >= 0),
    resolved_at           date NOT NULL
);

-- ナレッジ記事（検索対象）
CREATE TABLE knowledge_articles (
    id         text PRIMARY KEY CHECK (id <> ''),
    title      text NOT NULL CHECK (title <> ''),
    category   text NOT NULL CHECK (category IN
                   ('tech_trouble', 'billing', 'account_procedure', 'how_to', 'feedback', 'other')),
    content    text NOT NULL CHECK (content <> ''),
    tags       jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(tags) = 'array'),
    updated_at date NOT NULL
);

-- 埋め込み。文書1件×埋め込みモデル1つにつき1行。
-- content_hash は「件名＋改行＋本文」の SHA-1。アプリはこれと現在の本文を比べ、違えば作り直す（⑧）。
-- 次元数は列の型で固定しない（モデルを替えると次元が変わるため。検索は必ず model で絞る）。索引は張らない（④）。
CREATE TABLE embeddings (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id    text REFERENCES past_tickets (id) ON DELETE CASCADE,
    article_id   text REFERENCES knowledge_articles (id) ON DELETE CASCADE,
    model        text NOT NULL CHECK (model <> ''),
    content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{40}$'),
    embedding    vector NOT NULL,
    CONSTRAINT embeddings_one_document CHECK (num_nonnulls(ticket_id, article_id) = 1),
    CONSTRAINT embeddings_ticket_model_key UNIQUE (ticket_id, model),
    CONSTRAINT embeddings_article_model_key UNIQUE (article_id, model)
);

-- 会話ログ。分析1回につき1行。件名・本文は原文、結果は応答の JSON。メールアドレスは持たない（⑩）。
CREATE TABLE conversation_logs (
    analysis_id    text PRIMARY KEY CHECK (analysis_id <> ''),
    ticket_title   text NOT NULL,
    ticket_content text NOT NULL,
    result         jsonb NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);

-- 監査ログ。担当者の承認／差し戻し1回につき1行。原文は持たずハッシュだけ。
-- 同じ analysis_id への判定は弾かず全件残す（訂正の記録）。最新は下のビューで採る（⑥）。
CREATE TABLE audit_decisions (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recorded_at   timestamptz NOT NULL,
    analysis_id   text NOT NULL REFERENCES conversation_logs (analysis_id),
    decision      text NOT NULL CHECK (decision IN ('approved', 'rejected')),
    reason        text NOT NULL,
    category_hash text NOT NULL CHECK (category_hash ~ '^[0-9a-f]{64}$'),
    response_hash text NOT NULL CHECK (response_hash ~ '^[0-9a-f]{64}$'),
    edited        boolean NOT NULL,
    CONSTRAINT audit_decisions_rejected_needs_reason CHECK (decision <> 'rejected' OR btrim(reason) <> '')
);

CREATE VIEW audit_decisions_latest AS
SELECT DISTINCT ON (analysis_id)
       id, recorded_at, analysis_id, decision, reason, category_hash, response_hash, edited
  FROM audit_decisions
 ORDER BY analysis_id, recorded_at DESC, id DESC;

-- 権限（⑨）。アプリ用ロールには必要な操作だけを許す。
--   文書表：参照のみ（中身を変えるのは移行スクリプト＝所有者）
--   埋め込み：参照・追加・更新（本文が変わった文書の作り直し）
--   会話ログ・監査ログ：追加と参照のみ（更新・削除を許さない）
GRANT USAGE ON SCHEMA public TO triage_app;
GRANT SELECT ON past_tickets, knowledge_articles TO triage_app;
GRANT SELECT, INSERT, UPDATE ON embeddings TO triage_app;
GRANT SELECT, INSERT ON conversation_logs, audit_decisions TO triage_app;
GRANT SELECT ON audit_decisions_latest TO triage_app;
