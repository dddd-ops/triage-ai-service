-- 002_crm_writebacks を戻す。書き戻しの記録（未送信の送信内容を含む）と、会話ログの問合せ番号が消える。
-- 実行：scripts/migrate_json_to_db.py --down 002_crm_writebacks --yes

DROP TABLE IF EXISTS crm_writebacks;
ALTER TABLE conversation_logs DROP COLUMN IF EXISTS ticket_id;
