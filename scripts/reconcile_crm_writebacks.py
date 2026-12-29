"""監査ログ・書き戻しの記録・CRM 側の記録の突き合わせ（第3期-3・2026-12-26・No.81）。LLM は呼ばない。

使い方（リポジトリ直下で。DB とモック CRM が起動していること）:
    .venv\\Scripts\\python.exe scripts\\reconcile_crm_writebacks.py                （件数と不一致の一覧）
    .venv\\Scripts\\python.exe scripts\\reconcile_crm_writebacks.py --ticket 1001  （問合せ番号1つの履歴を時刻順に）

突き合わせの方法（規則は app/core/crm_writeback.py。docs/書き戻し_設計メモ.md 2章 (f)）:
  監査ログ（audit_decisions）を時刻順にたどり、問合せ番号ごとに「あるべき CRM の状態」を計算する。
  それを CRM 側の記録と比べ、不一致を5区分で出す。
    1 承認が有効なのに CRM に無い（未送信・失敗を含む。再送で解消する）
    2 CRM が示す分析が違う
    3 内容のハッシュが違う（こちらが送った内容と、CRM がいま持っている内容が違う）
    4 取り消されているべきなのに有効
    5 CRM にあるがこちらの記録に無い
不一致が1件でもあれば終了コード 1。CRM に接続できなければ終了コード 2。
--ticket は DB だけを読む（CRM が止まっていても使える）。本文と回答案の原文は表示しない。
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.crm_writeback import reconcile  # noqa: E402
from app.services.crm_client import CrmClient, CrmUnavailableError  # noqa: E402
from app.services.db_store import DbStore  # noqa: E402


def format_report(report: dict[str, Any]) -> str:
    """件数と不一致を Markdown の表にする（手順書の結果表に貼れる形）"""
    lines = ["| 項目 | 件数 |", "|---|---|"]
    lines += [f"| {name} | {n} |" for name, n in report["counts"].items()]
    lines.append(f"| 不一致 | {len(report['mismatches'])} |")
    if report["mismatches"]:
        lines += ["", "| 不一致の区分 | 問合せ番号 | 内容 |", "|---|---|---|"]
        lines += [f"| {m['kind']} | {m['ticket_id']} | {m['detail']} |" for m in report["mismatches"]]
    return "\n".join(lines)


def format_history(ticket_id: int, rows: list[dict[str, Any]]) -> str:
    """問合せ番号1つの履歴を Markdown の表にする"""
    if not rows:
        return f"問合せ番号 {ticket_id} の記録はありません"
    lines = [f"問合せ番号 {ticket_id} の履歴", "", "| 日時（UTC） | 種別 | analysis_id | 内容 |", "|---|---|---|---|"]
    lines += [f"| {r['at']} | {r['kind']} | {r['analysis_id']} | {r['detail']} |" for r in rows]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="監査ログ・書き戻しの記録・CRM 側の記録の突き合わせ")
    parser.add_argument("--ticket", type=int, metavar="番号", help="問合せ番号1つの履歴を時刻順に表示する")
    args = parser.parse_args()
    store = DbStore()
    if args.ticket is not None:
        print(format_history(args.ticket, store.ticket_history(args.ticket)))
        return
    try:
        crm_records = asyncio.run(CrmClient().list_records())
    except CrmUnavailableError as e:
        print(f"CRM の記録を読めません: {e}")
        print("モック CRM を起動してから実行してください（scripts\\mock_crm.py の先頭の手順）")
        raise SystemExit(2) from e
    report = reconcile(store.list_decisions_with_ticket(), store.list_writebacks(), crm_records)
    print(format_report(report))
    if report["mismatches"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
