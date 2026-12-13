"""承認／差し戻しの監査ログ（第3期-1・2026-12-13・No.79）。

担当者が画面で押した判定を、改ざん検知できる形で1行ずつ jsonl に残す。
書き先はこのファイルの append_decision() に閉じ込める。第3期-2 で DB のテーブル、
第3期-3 でモック CRM への書き戻しに差し替えるときは、この関数の中だけを変える。

1行の項目:
  recorded_at   記録日時（UTC・ISO 8601）
  analysis_id   /v1/analysis が返した job_id（司令塔の orchestration_id。相関ID）
  decision      approved（業務の判断として採用）／ rejected（不適切だった記録。再分析の依頼ではない）
  reason        差し戻しの理由（承認時は空でよい）
  category_hash 表示していた分類の SHA-256
  response_hash 回答案（担当者の編集後）の SHA-256
  edited        担当者が回答案を編集したか
原文（問合せ・回答案）はログに残さない。個人情報を監査ログに持ち込まないため、ハッシュだけにする。
"""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict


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


def append_decision(record: Dict[str, Any], path: Path) -> Path:
    """監査ログに1行追記する。書き先の差し替え（DB・CRM）はこの関数だけを変える"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path
