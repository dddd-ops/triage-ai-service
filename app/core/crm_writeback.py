"""書き戻しの規則（第3期-3・2026-12-26・No.81）。DB も HTTP も使わない純粋ロジック。

担当者の判定1件から「外部の CRM に何を送るか」を決め、あとで監査ログ・書き戻しの記録・CRM 側の記録の
3つを突き合わせる。決定の根拠は docs/書き戻し_設計メモ.md 2章。

用語:
  問合せ番号（ticket_id）  CRM 側の問合せの番号。CRM の記録は問合せ番号につき1件。0 は「不明」
  analysis_id            分析の実行1回の番号。同じ問合せを再分析すると別の番号になる
  登録（upsert）          承認した結果を CRM の記録に書く。同じ問合せ番号なら上書きして版が上がる
  取り消し（withdraw）     承認を差し戻しに訂正したとき、CRM の記録の状態を「取り消し」にする（削除はしない）

監査ログとの役割の違い:
  監査ログ（audit_decisions）は「誰がいつ何を判定したか」の証跡で、原文を持たずハッシュだけを持つ。
  CRM は業務で回答案を使う場所なので、原文（編集後の回答案）を渡す。こちらの DB には送信内容のハッシュと
  送信の状態だけを残し、原文は送信に成功するまでの間だけ持つ（CRM が止まっていたときの再送のため）。
"""

import hashlib
import json
from typing import Any

ACTION_UPSERT = "upsert"
ACTION_WITHDRAW = "withdraw"

# 突き合わせの不一致5区分（設計メモ 2章 (f)）
MISMATCH_MISSING = "1 承認が有効なのに CRM に無い"
MISMATCH_OTHER_ANALYSIS = "2 CRM が示す分析が違う"
MISMATCH_HASH = "3 内容のハッシュが違う"
MISMATCH_NOT_WITHDRAWN = "4 取り消されているべきなのに有効"
MISMATCH_UNKNOWN_IN_CRM = "5 CRM にあるがこちらの記録に無い"

# CRM の記録のうち、送信内容と同じ項目（ハッシュの対象）
_PAYLOAD_KEYS = ("ticket_id", "analysis_id", "category", "urgency", "response_text", "approved_at")


def payload_hash(payload: dict[str, Any]) -> str:
    """送信内容の SHA-256（16進）。キーの並び順に左右されないよう、並べ替えた JSON から計算する"""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def idempotency_key(analysis_id: str, decision_id: int) -> str:
    """冪等キー。同じ判定を何度送っても CRM 側で1回分として扱ってもらうための目印"""
    return f"{analysis_id}:{decision_id}"


def build_upsert_payload(record: dict[str, Any], ticket_id: int, fields: dict[str, str]) -> dict[str, Any]:
    """承認1件から CRM に登録する内容を作る。fields は画面に表示していた分類・緊急度・編集後の回答案"""
    return {
        "ticket_id": ticket_id,
        "analysis_id": record["analysis_id"],
        "category": fields.get("category", ""),
        "urgency": fields.get("urgency", ""),
        "response_text": fields.get("response_text", ""),
        "approved_at": record["recorded_at"],
    }


def crm_record_payload(crm_record: dict[str, Any]) -> dict[str, Any]:
    """CRM 側の記録から、送信内容と同じ項目だけを取り出す（ハッシュを比べるため）"""
    return {k: crm_record.get(k) for k in _PAYLOAD_KEYS}


def plan_writeback(
    record: dict[str, Any],
    fields: dict[str, str],
    decision_id: int,
    ticket_id: int,
    last_row: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """判定1件について、CRM に送るもの（無ければ None）を決める。

    last_row はその問合せ番号の書き戻しの記録のうち最新の1件（状態を問わない。無ければ None）。
    規則:
      問合せ番号が 0（不明）        送らない（CRM のどの記録か決められない）
      承認                         登録を送る
      差し戻し                     最新の記録が「同じ分析の登録」のときだけ取り消しを送る。
                                   送信に失敗した登録でも取り消す（応答だけ失われ、CRM には届いている場合があるため）
    """
    if ticket_id <= 0:
        return None
    if record["decision"] == "approved":
        action = ACTION_UPSERT
        payload = build_upsert_payload(record, ticket_id, fields)
    else:
        if not last_row or last_row["action"] != ACTION_UPSERT or last_row["analysis_id"] != record["analysis_id"]:
            return None
        action = ACTION_WITHDRAW
        payload = {"ticket_id": ticket_id, "analysis_id": record["analysis_id"], "withdrawn_at": record["recorded_at"]}
    return {
        "action": action,
        "idempotency_key": idempotency_key(record["analysis_id"], decision_id),
        "payload": payload,
        "payload_hash": payload_hash(payload),
    }


def expected_states(decisions: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """監査ログを時刻順にたどり、問合せ番号ごとの「あるべき CRM の状態」を返す。

    decisions の各行は id・recorded_at・analysis_id・decision・ticket_id。plan_writeback と同じ規則で進める
    （承認＝その分析で有効、同じ分析への差し戻し＝取り消し、別の分析への差し戻し＝変化なし）。
    """
    states: dict[int, dict[str, Any]] = {}
    for d in sorted(decisions, key=lambda x: (str(x["recorded_at"]), x["id"])):
        ticket_id = d["ticket_id"]
        if ticket_id <= 0:
            continue
        if d["decision"] == "approved":
            states[ticket_id] = {"status": "active", "analysis_id": d["analysis_id"], "decision_id": d["id"]}
        else:
            current = states.get(ticket_id)
            if current and current["status"] == "active" and current["analysis_id"] == d["analysis_id"]:
                states[ticket_id] = {"status": "withdrawn", "analysis_id": d["analysis_id"], "decision_id": d["id"]}
    return states


def reconcile(
    decisions: list[dict[str, Any]], writebacks: list[dict[str, Any]], crm_records: list[dict[str, Any]]
) -> dict[str, Any]:
    """監査ログ・書き戻しの記録・CRM 側の記録を突き合わせ、件数と不一致の一覧を返す。

    writebacks の各行は decision_id・ticket_id・action・status・payload_hash。
    crm_records の各行は ticket_id・analysis_id・status（active／withdrawn）と送信内容の各項目。
    """
    expected = expected_states(decisions)
    wb_by_decision = {w["decision_id"]: w for w in writebacks}
    crm_by_ticket = {int(r["ticket_id"]): r for r in crm_records}
    mismatches: list[dict[str, Any]] = []

    def add(kind: str, ticket_id: int, detail: str) -> None:
        mismatches.append({"kind": kind, "ticket_id": ticket_id, "detail": detail})

    for ticket_id in sorted(expected):
        exp = expected[ticket_id]
        rec = crm_by_ticket.get(ticket_id)
        if exp["status"] == "withdrawn":
            if rec and rec.get("status") == "active":
                add(MISMATCH_NOT_WITHDRAWN, ticket_id, f"analysis_id {exp['analysis_id']} の承認は差し戻しに訂正済み")
            continue
        wb = wb_by_decision.get(exp["decision_id"])
        wb_status = wb["status"] if wb else "記録なし"
        if not rec or rec.get("status") != "active":
            crm_state = "記録なし" if not rec else "取り消し"
            add(MISMATCH_MISSING, ticket_id, f"書き戻しの状態 {wb_status}・CRM {crm_state}")
        elif rec.get("analysis_id") != exp["analysis_id"]:
            add(
                MISMATCH_OTHER_ANALYSIS,
                ticket_id,
                f"あるべき {exp['analysis_id']}・CRM {rec.get('analysis_id')}・書き戻しの状態 {wb_status}",
            )
        elif not wb or payload_hash(crm_record_payload(rec)) != wb["payload_hash"]:
            add(MISMATCH_HASH, ticket_id, f"analysis_id {exp['analysis_id']}・書き戻しの状態 {wb_status}")
    for ticket_id in sorted(set(crm_by_ticket) - set(expected)):
        add(MISMATCH_UNKNOWN_IN_CRM, ticket_id, f"CRM の analysis_id {crm_by_ticket[ticket_id].get('analysis_id')}")

    statuses = [w["status"] for w in writebacks]
    counts = {
        "判定（承認）": sum(d["decision"] == "approved" for d in decisions),
        "判定（差し戻し）": sum(d["decision"] == "rejected" for d in decisions),
        "問合せ番号が不明の承認（書き戻し対象外）": sum(
            d["decision"] == "approved" and d["ticket_id"] <= 0 for d in decisions
        ),
        "書き戻しの記録（送信済み）": statuses.count("sent"),
        "書き戻しの記録（未送信・失敗）": statuses.count("pending") + statuses.count("failed"),
        "書き戻しの記録（置き換え済み）": statuses.count("superseded"),
        "あるべき CRM の記録（有効）": sum(e["status"] == "active" for e in expected.values()),
        "あるべき CRM の記録（取り消し）": sum(e["status"] == "withdrawn" for e in expected.values()),
        "CRM の記録（有効）": sum(r.get("status") == "active" for r in crm_records),
        "CRM の記録（取り消し）": sum(r.get("status") == "withdrawn" for r in crm_records),
    }
    return {"counts": counts, "mismatches": mismatches}
