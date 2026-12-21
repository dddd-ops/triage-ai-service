-- 001_init の戻し（全表を消す。データも消える）。
-- 実行：scripts/migrate_json_to_db.py --down 001_init
-- 監査ログ・会話ログも消えるため、残したい場合は先に pg_dump で退避する。
-- 拡張（vector）とロール（triage_app）は残す（他の版が使うため）。

DROP VIEW IF EXISTS audit_decisions_latest;
DROP TABLE IF EXISTS audit_decisions;
DROP TABLE IF EXISTS conversation_logs;
DROP TABLE IF EXISTS embeddings;
DROP TABLE IF EXISTS knowledge_articles;
DROP TABLE IF EXISTS past_tickets;
