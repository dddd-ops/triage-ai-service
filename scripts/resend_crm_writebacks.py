"""CRM に届いていない書き戻しの再送（第3期-3・2026-12-26・No.81）。LLM は呼ばない。

使い方（リポジトリ直下で。DB とモック CRM が起動していること）:
    .venv\\Scripts\\python.exe scripts\\resend_crm_writebacks.py            （未送信・失敗の行を送る）
    .venv\\Scripts\\python.exe scripts\\resend_crm_writebacks.py --dry-run  （送らずに対象だけ表示する）

対象は書き戻しの記録（crm_writebacks 表）のうち、状態が pending（未送信）・failed（失敗）の行。
同じ問合せ番号の古い行は、新しい判定が記録された時点で superseded（置き換え済み）になっているため、
ここで送るのは問合せ番号ごとに最新の1件だけになる（古い承認が新しい承認を上書きすることは無い）。
送信には最初と同じ冪等キーを使う。前回の送信が実は届いていた場合、CRM は処理済みとして扱い、記録は増えない。
1件でも送れなければ終了コード 1。
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.crm_client import CrmClient, deliver  # noqa: E402
from app.services.db_store import DbStore  # noqa: E402


async def resend_all(
    store: Any, crm: CrmClient, dry_run: bool = False, only: Callable[[dict[str, Any]], bool] | None = None
) -> list[dict[str, Any]]:
    """未送信の書き戻しを古い順に送り、1件ごとの結果（表の行）を返す。store は DbStore か単体テストの代役。

    only を渡すと、それが真を返す行だけを送る（確認スクリプトが、確認用の行だけを使い捨てのモック CRM に送るため。
    手元の本当の未送信分を、別の相手に送って「送信済み」にしてしまわない）。
    """
    rows = []
    for wb in store.list_unsent_writebacks():
        if only is not None and not only(wb):
            continue
        row = {
            "id": wb["id"],
            "ticket_id": wb["ticket_id"],
            "analysis_id": wb["analysis_id"],
            "action": wb["action"],
            "before": wb["status"],
        }
        if dry_run:
            row.update(after=wb["status"], note="送っていません（--dry-run）")
        else:
            result = await deliver(wb, crm, store)
            if result.ok:
                note = "CRM は処理済みと応答（前回の送信が届いていた）" if result.replayed else result.error
                row.update(after="sent", note=note or result.crm_record_id)
            else:
                row.update(after="failed", note=result.error)
        rows.append(row)
    return rows


def format_rows(rows: list[dict[str, Any]]) -> str:
    """結果を Markdown の表にする（手順書の結果表に貼れる形）"""
    lines = ["| id | 問合せ番号 | analysis_id | 操作 | 送信前 | 送信後 | 補足 |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(
            f"| {r['id']} | {r['ticket_id']} | {r['analysis_id']} | {r['action']} | {r['before']} | {r['after']} | {r['note']} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="CRM に届いていない書き戻しの再送")
    parser.add_argument("--dry-run", action="store_true", help="送らずに対象だけ表示する")
    args = parser.parse_args()
    rows = asyncio.run(resend_all(DbStore(), CrmClient(), dry_run=args.dry_run))
    if not rows:
        print("再送の対象はありません（未送信・失敗の書き戻しは 0 件）")
        return
    print(format_rows(rows))
    remaining = sum(r["after"] != "sent" for r in rows)
    print(f"\n対象 {len(rows)} 件 / 送信済み {len(rows) - remaining} 件 / 残り {remaining} 件")
    if remaining and not args.dry_run:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
