"""合否判定の単体テスト。LLM不要の純粋ロジックのみを検証する。"""

from app.core.verdict import decide_verdict
from app.models.agent_schemas import Issue


def crit(fixable=False):
    return Issue(message="x", severity="critical", fixable=fixable)


def minor():
    return Issue(message="x", severity="minor", fixable=False)


def test_指摘なしはok():
    assert decide_verdict([], [], retry_count=0) == ("ok", False)


def test_軽微のみはok():
    assert decide_verdict([], [minor(), minor()], retry_count=0) == ("ok", False)


def test_修正不能な致命は再試行せず注記():
    assert decide_verdict([crit(fixable=False)], [], retry_count=0) == ("ok_with_notes", False)


def test_修正可能な致命は初回のみ再試行():
    assert decide_verdict([crit(fixable=True)], [], retry_count=0) == ("ok_with_notes", True)


def test_再試行は1回まで():
    assert decide_verdict([crit(fixable=True)], [], retry_count=1) == ("ok_with_notes", False)


def test_混在時は致命が支配する():
    assert decide_verdict([crit(fixable=False)], [minor()], retry_count=0) == ("ok_with_notes", False)
