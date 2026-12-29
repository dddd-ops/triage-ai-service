"""第3期-3（2026-12-26・No.81）: 書き戻しの純粋ロジック（app/core/crm_writeback.py）の単体テスト。

DB も HTTP も使わない。確かめる内容は次のとおり（docs/書き戻し_設計メモ.md 2章）。

- 送信内容と、そのハッシュ・冪等キーの形
- 判定1件から「CRM に何を送るか」を決める規則（承認＝登録、初回の差し戻し＝送らない、訂正の差し戻し＝取り消し、
  問合せ番号が不明＝送らない）
- 監査ログを時刻順にたどって「あるべき CRM の状態」を出す計算と、実際との不一致5区分
"""

from app.core import crm_writeback as cw

FIELDS = {"category": "billing", "urgency": "high", "response_text": "ご連絡ありがとうございます。"}


def _record(analysis_id: str, decision: str, at: str = "2026-12-26T01:00:00+00:00") -> dict:
    return {"recorded_at": at, "analysis_id": analysis_id, "decision": decision}


# ---- 送信内容・ハッシュ・冪等キー ----


def test_upsert_payload_has_the_agreed_items():
    payload = cw.build_upsert_payload(_record("orch-1", "approved"), 1001, FIELDS)
    assert payload == {
        "ticket_id": 1001,
        "analysis_id": "orch-1",
        "category": "billing",
        "urgency": "high",
        "response_text": "ご連絡ありがとうございます。",
        "approved_at": "2026-12-26T01:00:00+00:00",
    }


def test_payload_hash_ignores_key_order_and_changes_with_content():
    a = {"ticket_id": 1, "response_text": "あ"}
    b = {"response_text": "あ", "ticket_id": 1}
    assert cw.payload_hash(a) == cw.payload_hash(b)
    assert len(cw.payload_hash(a)) == 64
    assert cw.payload_hash(a) != cw.payload_hash({"ticket_id": 1, "response_text": "い"})


def test_idempotency_key_is_analysis_id_and_decision_id():
    assert cw.idempotency_key("orch-1", 42) == "orch-1:42"


# ---- 判定1件 → 書き戻しの計画 ----


def test_approval_plans_an_upsert():
    plan = cw.plan_writeback(_record("orch-1", "approved"), FIELDS, decision_id=7, ticket_id=1001, last_row=None)
    assert plan["action"] == "upsert"
    assert plan["idempotency_key"] == "orch-1:7"
    assert plan["payload"]["response_text"] == "ご連絡ありがとうございます。"
    assert plan["payload_hash"] == cw.payload_hash(plan["payload"])


def test_first_rejection_plans_nothing():
    assert cw.plan_writeback(_record("orch-1", "rejected"), FIELDS, 7, 1001, last_row=None) is None


def test_rejection_after_approval_of_the_same_analysis_plans_a_withdrawal():
    last = {"analysis_id": "orch-1", "action": "upsert", "status": "sent"}
    plan = cw.plan_writeback(_record("orch-1", "rejected", "2026-12-26T02:00:00+00:00"), FIELDS, 8, 1001, last)
    assert plan["action"] == "withdraw"
    assert plan["payload"] == {
        "ticket_id": 1001,
        "analysis_id": "orch-1",
        "withdrawn_at": "2026-12-26T02:00:00+00:00",
    }
    # 取り消しには回答案の原文を載せない
    assert "response_text" not in plan["payload"]


def test_rejection_withdraws_even_when_the_approval_was_not_delivered():
    """送信に失敗した承認も「届いたかもしれない」ので、取り消しを計画する（応答だけ失われた場合に備える）"""
    last = {"analysis_id": "orch-1", "action": "upsert", "status": "failed"}
    assert cw.plan_writeback(_record("orch-1", "rejected"), FIELDS, 8, 1001, last)["action"] == "withdraw"


def test_rejection_of_another_analysis_plans_nothing():
    """CRM がいま示しているのは別の分析（orch-2）。orch-1 の差し戻しでは何も送らない"""
    last = {"analysis_id": "orch-2", "action": "upsert", "status": "sent"}
    assert cw.plan_writeback(_record("orch-1", "rejected"), FIELDS, 8, 1001, last) is None


def test_second_rejection_plans_nothing():
    last = {"analysis_id": "orch-1", "action": "withdraw", "status": "sent"}
    assert cw.plan_writeback(_record("orch-1", "rejected"), FIELDS, 9, 1001, last) is None


def test_unknown_ticket_number_plans_nothing():
    """問合せ番号 0（不明）は CRM のどの記録か決められないので送らない"""
    assert cw.plan_writeback(_record("orch-1", "approved"), FIELDS, 7, 0, last_row=None) is None


# ---- あるべき CRM の状態と突き合わせ ----


def _d(id_: int, at: str, analysis_id: str, decision: str, ticket_id: int) -> dict:
    return {"id": id_, "recorded_at": at, "analysis_id": analysis_id, "decision": decision, "ticket_id": ticket_id}


def test_expected_states_replays_the_audit_log_in_time_order():
    decisions = [
        _d(3, "2026-12-26T03:00", "orch-B", "approved", 1001),  # 再分析の承認が上書きする
        _d(1, "2026-12-26T01:00", "orch-A", "approved", 1001),
        _d(2, "2026-12-26T02:00", "orch-A", "rejected", 1002),  # 初回の差し戻しは何も作らない
        _d(4, "2026-12-26T04:00", "orch-C", "approved", 1003),
        _d(5, "2026-12-26T05:00", "orch-C", "rejected", 1003),  # 訂正 → 取り消し
        _d(6, "2026-12-26T06:00", "orch-Z", "approved", 0),  # 問合せ番号が不明 → 対象外
    ]
    assert cw.expected_states(decisions) == {
        1001: {"status": "active", "analysis_id": "orch-B", "decision_id": 3},
        1003: {"status": "withdrawn", "analysis_id": "orch-C", "decision_id": 5},
    }


def _crm(ticket_id: int, analysis_id: str, status: str = "active", text: str = "回答") -> dict:
    return {
        "ticket_id": ticket_id,
        "analysis_id": analysis_id,
        "category": "billing",
        "urgency": "high",
        "response_text": text,
        "approved_at": "2026-12-26T01:00",
        "status": status,
    }


def _wb(decision_id: int, ticket_id: int, crm_record: dict, status: str = "sent") -> dict:
    return {
        "decision_id": decision_id,
        "ticket_id": ticket_id,
        "action": "upsert",
        "status": status,
        "payload_hash": cw.payload_hash(cw.crm_record_payload(crm_record)),
    }


def test_reconcile_reports_no_mismatch_when_all_three_agree():
    rec = _crm(1001, "orch-A")
    out = cw.reconcile([_d(1, "2026-12-26T01:00", "orch-A", "approved", 1001)], [_wb(1, 1001, rec)], [rec])
    assert out["mismatches"] == []
    assert out["counts"]["判定（承認）"] == 1
    assert out["counts"]["CRM の記録（有効）"] == 1


def test_reconcile_kind1_approved_but_missing_in_crm():
    rec = _crm(1001, "orch-A")
    out = cw.reconcile(
        [_d(1, "2026-12-26T01:00", "orch-A", "approved", 1001)], [_wb(1, 1001, rec, status="failed")], []
    )
    assert [m["kind"] for m in out["mismatches"]] == [cw.MISMATCH_MISSING]
    assert out["mismatches"][0]["ticket_id"] == 1001
    assert "failed" in out["mismatches"][0]["detail"]


def test_reconcile_kind2_crm_shows_another_analysis():
    old = _crm(1001, "orch-A")
    decisions = [
        _d(1, "2026-12-26T01:00", "orch-A", "approved", 1001),
        _d(2, "2026-12-26T02:00", "orch-B", "approved", 1001),
    ]
    out = cw.reconcile(decisions, [_wb(1, 1001, old), _wb(2, 1001, _crm(1001, "orch-B"), "failed")], [old])
    assert [m["kind"] for m in out["mismatches"]] == [cw.MISMATCH_OTHER_ANALYSIS]


def test_reconcile_kind3_content_hash_differs():
    sent = _crm(1001, "orch-A", text="承認した回答")
    in_crm = _crm(1001, "orch-A", text="CRM 側で書き換わった回答")
    out = cw.reconcile([_d(1, "2026-12-26T01:00", "orch-A", "approved", 1001)], [_wb(1, 1001, sent)], [in_crm])
    assert [m["kind"] for m in out["mismatches"]] == [cw.MISMATCH_HASH]


def test_reconcile_kind4_should_be_withdrawn_but_still_active():
    rec = _crm(1001, "orch-A")
    decisions = [
        _d(1, "2026-12-26T01:00", "orch-A", "approved", 1001),
        _d(2, "2026-12-26T02:00", "orch-A", "rejected", 1001),
    ]
    out = cw.reconcile(decisions, [_wb(1, 1001, rec)], [rec])
    assert [m["kind"] for m in out["mismatches"]] == [cw.MISMATCH_NOT_WITHDRAWN]
    # 取り消し済みなら一致。CRM に記録が無い場合も「有効な記録が無い」ので一致とみなす
    assert cw.reconcile(decisions, [_wb(1, 1001, rec)], [_crm(1001, "orch-A", "withdrawn")])["mismatches"] == []
    assert cw.reconcile(decisions, [_wb(1, 1001, rec)], [])["mismatches"] == []


def test_reconcile_kind5_crm_has_a_ticket_we_never_decided():
    out = cw.reconcile([], [], [_crm(9999, "orch-X")])
    assert [m["kind"] for m in out["mismatches"]] == [cw.MISMATCH_UNKNOWN_IN_CRM]


def test_reconcile_counts_approvals_without_ticket_number_separately():
    out = cw.reconcile([_d(1, "2026-12-26T01:00", "orch-Z", "approved", 0)], [], [])
    assert out["mismatches"] == []
    assert out["counts"]["問合せ番号が不明の承認（書き戻し対象外）"] == 1
