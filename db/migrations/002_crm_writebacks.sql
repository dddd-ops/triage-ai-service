-- 002_crm_writebacks：書き戻しの記録と、会話ログの問合せ番号（第3期-3・2026-12-26・No.81）
-- 適用：scripts/migrate_json_to_db.py が所有者ロール（triage_owner）で実行し、schema_migrations に記録する。
-- 戻し方：002_crm_writebacks.down.sql（書き戻しの記録と問合せ番号の列を消す。監査ログ・会話ログの他の列は残る）。
-- 約束は docs/書き戻し_設計メモ.md 2章・3章（データ層の約束 docs/データ層_設計メモ.md 3章を引き継ぐ）。

-- 会話ログに問合せ番号（CRM 側の問合せの番号）を持たせる。同じ問合せを再分析しても同じ番号で追える。
-- 0 は「不明」。この列を足す前の行は番号を保存していなかったため 0 で埋まる（既定値）。
ALTER TABLE conversation_logs
    ADD COLUMN ticket_id bigint NOT NULL DEFAULT 0 CHECK (ticket_id >= 0);

-- 書き戻しの記録。CRM に送るもの1件につき1行（承認＝登録 upsert、承認の訂正＝取り消し withdraw）。
-- 判定の記録（audit_decisions）と同じトランザクションで追加するので、「承認はあるが送る予定が無い」状態は起きない。
-- 状態：pending＝未送信（追加した直後）／sent＝送信済み／failed＝送信に失敗（再送待ち）／
--       superseded＝置き換え済み（同じ問合せ番号に新しい行ができたので、もう送らない）
-- payload は送信内容（編集後の回答案の原文を含む）。未送信・失敗の間だけ持ち、送信済み・置き換え済みになったら空にする。
--   CRM が止まっていたときに再送するため。全列 NOT NULL の約束（データ層 ①）の例外で、下の制約で空の条件を縛る。
-- 監査ログは追記のみのまま。状態の更新が要るのはこの表だけなので、表を分けて更新の権限をここだけに付ける。
CREATE TABLE crm_writebacks (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision_id     bigint NOT NULL UNIQUE REFERENCES audit_decisions (id),
    analysis_id     text NOT NULL REFERENCES conversation_logs (analysis_id),
    ticket_id       bigint NOT NULL CHECK (ticket_id > 0),
    action          text NOT NULL CHECK (action IN ('upsert', 'withdraw')),
    idempotency_key text NOT NULL UNIQUE CHECK (idempotency_key <> ''),
    payload_hash    text NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
    payload         jsonb,
    status          text NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'sent', 'failed', 'superseded')),
    crm_record_id   text NOT NULL DEFAULT '',
    attempts        integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error      text NOT NULL DEFAULT '',
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT crm_writebacks_payload_only_while_unsent
        CHECK ((status IN ('pending', 'failed')) = (payload IS NOT NULL))
);

-- 権限。アプリ用ロールは追加・参照・更新（状態と試行回数）。削除は許さない。
-- 監査ログ・会話ログの権限（追加と参照のみ）は 001 のまま変えない。
GRANT SELECT, INSERT, UPDATE ON crm_writebacks TO triage_app;
