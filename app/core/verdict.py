"""合否判定の純粋ロジック。
LLMや評価エージェントに依存させないことで、単体テストと説明責任を成立させる。
ルールの根拠: 02_要件定義/合否再設計_仕様.html
"""

from typing import List, Tuple

from app.models.agent_schemas import Issue

RETRY_LIMIT = 1  # 再試行は1回まで（直らない再試行はコスト3倍の空回り・実測済み）


def decide_verdict(
    critical_issues: List[Issue],
    minor_issues: List[Issue],
    retry_count: int,
) -> Tuple[str, bool]:
    """(verdict, retryable) を返す。
    verdict: 致命が1件でもあれば "ok_with_notes"、なければ "ok"。軽微は合否に影響しない。
    retryable: 致命の中に fixable があり、かつ再試行枠が残っている場合のみ True。
    """
    if not critical_issues:
        return "ok", False
    retryable = any(i.fixable for i in critical_issues) and retry_count < RETRY_LIMIT
    return "ok_with_notes", retryable
