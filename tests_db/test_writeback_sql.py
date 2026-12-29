"""書き戻しの SQL の確認（本物の DB を使う。第3期-3・2026-12-26・No.81）。

tests/ の単体テストは保存係をメモリ上の代役（FakeStore）に替えているため、SQL 文そのものの誤りは見つけられない。
ここでは同じ判定の列を「本物の DB の保存係」と「代役」に流し、書き戻しの記録の動きが一致することを確かめる。
CRM への通信はしない（送信結果は mark_writeback_sent／failed を直接呼んで作る）。

実行（リポジトリ直下で。先に docker compose up -d db と scripts\\migrate_json_to_db.py）:
    .venv\\Scripts\\python.exe -m pytest tests_db -q

確認用の行（analysis_id が sqlcheck- で始まる）は、終わったら所有者ロールで消す。
"""

import uuid

import pytest

from app.core.audit_log import build_decision_record, record_decision
from app.services.db_store import DbStore, UnknownAnalysisError
from scripts.migrate_json_to_db import _connect_owner
from tests.fakes import FakeStore

PREFIX = "sqlcheck-"
FIELDS = {"category": "billing", "urgency": "high", "response_text": "確認用の回答案（架空）"}


@pytest.fixture
def stores():
    """本物の DB の保存係と代役。同じ会話ログ（問合せ番号つき）を入れておく"""
    run = uuid.uuid4().hex[:8]
    base = 7_000_000_000_000 + (int(run, 16) % 1_000_000_000) * 100
    ids = {"A": f"{PREFIX}{run}-A", "B": f"{PREFIX}{run}-B", "C": f"{PREFIX}{run}-C", "Z": f"{PREFIX}{run}-Z"}
    tickets = {"A": base + 1, "B": base + 1, "C": base + 2, "Z": 0}  # A と B は同じ問合せ（再分析）。Z は番号が不明
    db, fake = DbStore(), FakeStore()
    for name, analysis_id in ids.items():
        for store in (db, fake):
            store.insert_conversation(analysis_id, f"件名{name}", "本文", {}, ticket_id=tickets[name])
    yield db, fake, ids, tickets
    conn = _connect_owner()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM crm_writebacks WHERE analysis_id LIKE %s", (PREFIX + "%",))
        cur.execute("DELETE FROM audit_decisions WHERE analysis_id LIKE %s", (PREFIX + "%",))
        cur.execute("DELETE FROM conversation_logs WHERE analysis_id LIKE %s", (PREFIX + "%",))
        conn.commit()
    finally:
        conn.close()


def _decide(store, analysis_id: str, decision: str):
    reason = "確認用" if decision == "rejected" else ""
    record = build_decision_record(analysis_id, decision, reason, "billing", FIELDS["response_text"], False)
    return record_decision(record, store, FIELDS)


def _view(rows: list[dict], ids: dict) -> list[tuple]:
    """比べる項目だけを取り出す（id や日時は DB と代役で違うため除く）"""
    mine = set(ids.values())
    return [
        (r["analysis_id"], r["ticket_id"], r["action"], r["status"], r["attempts"], r["crm_record_id"])
        for r in rows
        if r["analysis_id"] in mine
    ]


def test_db_and_fake_agree_on_a_sequence_of_decisions(stores):
    db, fake, ids, tickets = stores
    for store in (db, fake):
        first = _decide(store, ids["A"], "approved")  # 登録（未送信）
        store.mark_writeback_failed(first.writeback["id"], "CRM が HTTP 503 を返しました")
        second = _decide(store, ids["B"], "approved")  # 再分析の承認。古い未送信は置き換え済みになる
        store.mark_writeback_sent(second.writeback["id"], f"CRM-{tickets['B']}")
        third = _decide(store, ids["B"], "rejected")  # 訂正 → 取り消し（未送信のまま）
        assert third.writeback["action"] == "withdraw"
        assert _decide(store, ids["C"], "rejected").writeback is None  # 初回の差し戻しは送らない
        assert _decide(store, ids["Z"], "approved").writeback is None  # 問合せ番号が不明は送らない
        assert _decide(store, ids["A"], "rejected").writeback is None  # CRM が示しているのは B。A の差し戻しは送らない

    expected = [
        (ids["A"], tickets["A"], "upsert", "superseded", 1, ""),
        (ids["B"], tickets["B"], "upsert", "sent", 1, f"CRM-{tickets['B']}"),
        (ids["B"], tickets["B"], "withdraw", "pending", 0, ""),
    ]
    assert _view(db.list_writebacks(), ids) == expected
    assert _view(fake.writebacks, ids) == expected

    # 送信内容（原文）を持つのは未送信の行だけ
    assert [r["has_payload"] for r in db.list_writebacks() if r["analysis_id"] in ids.values()] == [False, False, True]

    # 再送の対象は未送信の1件だけで、送信内容は dict で返る
    unsent = [w for w in db.list_unsent_writebacks() if w["analysis_id"] in ids.values()]
    assert [(w["action"], w["status"]) for w in unsent] == [("withdraw", "pending")]
    assert unsent[0]["payload"]["analysis_id"] == ids["B"]
    assert unsent[0]["idempotency_key"] == f"{ids['B']}:{unsent[0]['decision_id']}"


def test_decisions_with_ticket_and_history(stores):
    db, _, ids, tickets = stores
    _decide(db, ids["A"], "approved")
    _decide(db, ids["B"], "rejected")
    decisions = [d for d in db.list_decisions_with_ticket() if d["analysis_id"] in ids.values()]
    assert [(d["analysis_id"], d["decision"], d["ticket_id"]) for d in decisions] == [
        (ids["A"], "approved", tickets["A"]),
        (ids["B"], "rejected", tickets["B"]),
    ]
    history = db.ticket_history(tickets["A"])
    # 並びは日時順。判定の日時はアプリの時計（秒単位）、書き戻しの日時は DB の時計なので、同じ秒の中の前後は問わない
    assert sorted(h["kind"] for h in history) == sorted(["分析", "分析", "判定", "書き戻し", "判定"])
    assert [h["kind"] for h in history][:2] == ["分析", "分析"]
    assert {h["analysis_id"] for h in history} == {ids["A"], ids["B"]}
    assert "確認用の回答案" not in str(history)  # 回答案の原文は履歴に出さない
    assert db.ticket_history(tickets["C"] + 50) == []


def test_marking_a_sent_row_again_changes_nothing(stores):
    """送信済みの行は、あとから失敗にも送信済みにも書き換わらない（更新の対象は未送信・失敗の行だけ）"""
    db, _, ids, tickets = stores
    wb = _decide(db, ids["C"], "approved").writeback
    db.mark_writeback_sent(wb["id"], "CRM-first")
    db.mark_writeback_failed(wb["id"], "あとから来た失敗")
    db.mark_writeback_sent(wb["id"], "CRM-second")
    row = [r for r in db.list_writebacks() if r["id"] == wb["id"]][0]
    assert (row["status"], row["crm_record_id"], row["attempts"], row["last_error"]) == ("sent", "CRM-first", 1, "")


def test_unknown_analysis_id_leaves_no_rows(stores):
    """会話ログに無い ID は 404 用の例外。判定も書き戻しの記録も残らない（1つのトランザクション）"""
    db, _, ids, _ = stores
    ghost = f"{PREFIX}ghost-{uuid.uuid4().hex[:8]}"
    record = build_decision_record(ghost, "approved", "", "billing", "x", False)
    with pytest.raises(UnknownAnalysisError):
        record_decision(record, db, FIELDS)
    assert [d for d in db.list_decisions_with_ticket() if d["analysis_id"] == ghost] == []
