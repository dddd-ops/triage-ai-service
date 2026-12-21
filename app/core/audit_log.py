"""承認／差し戻しの監査ログ（第3期-1・2026-12-13・No.79）。

担当者が画面で押した判定を、1件ずつ追記で残す。
書き先はこのファイルの append_decision() に閉じ込める。第3期-2（2026-12-16・No.80）で書き先を
jsonl ファイルから DB の audit_decisions 表に変えた。第3期-3 でモック CRM への書き戻しを足すときも、
この関数の中だけを変える。

1件の項目:
  recorded_at   記録日時（UTC・ISO 8601）
  analysis_id   /v1/analysis が返した job_id（司令塔の orchestration_id。相関ID。会話ログへの外部キー）
  decision      approved（業務の判断として採用）／ rejected（不適切だった記録。再分析の依頼ではない）
  reason        差し戻しの理由（承認時は空でよい）
  category_hash 表示していた分類の SHA-256
  response_hash 回答案（担当者の編集後）の SHA-256
  edited        担当者が回答案を編集したか
原文（問合せ・回答案）は監査ログに残さない。個人情報を監査ログに持ち込まないため、ハッシュだけにする。
同じ analysis_id への判定は弾かずに全件残す（訂正の記録。最新はビュー audit_decisions_latest）。
アプリ用の DB ロールには追加と参照だけを許し、更新・削除はできない（docs/データ層_設計メモ.md 3章 ⑥⑨）。
"""

import hashlib
from datetime import datetime, timezone
from typing import Any, Dict

# 応答の audit_log_path に入れる書き先の表示（項目は第3期-1 から残し、値だけ変えた）
AUDIT_DESTINATION = "db:audit_decisions"


def sha256_text(text: str) -> str:
    """文字列の SHA-256（16進）。画面に出していた内容の同一性確認に使う"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_decision_record(
    analysis_id: str,
    decision: str,
    reason: str,
    category: str,
    response_text: str,
    edited: bool,
) -> Dict[str, Any]:
    """監査ログ1行分の dict を作る（書き込みはしない。単体テストで形を確かめる対象）"""
    return {
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "analysis_id": analysis_id,
        "decision": decision,
        "reason": reason,
        "category_hash": sha256_text(category),
        "response_hash": sha256_text(response_text),
        "edited": edited,
    }


def append_decision(record: Dict[str, Any], store: Any) -> str:
    """監査ログに1件追記し、書き先の表示を返す。書き先の差し替え（DB・CRM）はこの関数だけを変える。

    store は保存係（app/services/db_store.py の DbStore。単体テストでは代役）。core から services を
    import しない約束（AGENTS.md 2章）のため、入口から受け取る。会話ログに無い analysis_id は
    保存係が UnknownAnalysisError を上げる。
    """
    store.insert_decision(record)
    return AUDIT_DESTINATION
