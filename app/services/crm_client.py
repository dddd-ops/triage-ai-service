"""CRM への送信係（第3期-3・2026-12-26・No.81）。書き戻しの HTTP をこのファイルに閉じ込める。

相手は外部の CRM の API（学習中は scripts/mock_crm.py のモック）。約束（docs/書き戻し_設計メモ.md 2章 (d)(e)）:
  - 送信は1回だけ。自動の再試行はしない。待つのは CRM_WRITEBACK_TIMEOUT_SECONDS まで
    （画面を待たせない。再送は scripts/resend_crm_writebacks.py が同じ冪等キーで行う）
  - 接続先のキーが未設定なら、送信を試みずに失敗として返す（つながらない相手に待たされない）
  - 失敗しても例外を上げず CrmResult で返す。判定の記録（監査ログ）は書き戻しの成否に左右されない
  - 失敗の内容に、送信内容（回答案の原文）や API キーを入れない

既存の app/services/mcp_gateway_service.py（分析前に顧客情報を取りに行く経路）は通さない。
"""

from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from loguru import logger

from app.core.config import settings
from app.core.crm_writeback import ACTION_UPSERT, ACTION_WITHDRAW

API_KEY_HEADER = "X-API-Key"
IDEMPOTENCY_HEADER = "Idempotency-Key"


@dataclass(frozen=True)
class CrmResult:
    """送信1回の結果。ok が False のとき error に理由（原文を含まない短い説明）が入る"""

    ok: bool
    crm_record_id: str = ""
    error: str = ""
    replayed: bool = False  # CRM が「同じ冪等キーをすでに処理済み」と答えた（二重に届いたが1回分として扱われた）


class CrmUnavailableError(Exception):
    """CRM の記録を読めない（突き合わせスクリプト用）"""


class WritebackStore(Protocol):
    """deliver() が使う保存係の呼び出し口（app/services/db_store.py の DbStore、単体テストでは代役）"""

    def mark_writeback_sent(self, writeback_id: int, crm_record_id: str) -> None: ...

    def mark_writeback_failed(self, writeback_id: int, error: str) -> None: ...


class CrmClient:
    """CRM の API を呼ぶ。接続先は .env の CRM_WRITEBACK_URL・CRM_WRITEBACK_API_KEY"""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = (settings.CRM_WRITEBACK_URL if base_url is None else base_url).rstrip("/")
        self._api_key = settings.CRM_WRITEBACK_API_KEY if api_key is None else api_key
        self._timeout = settings.CRM_WRITEBACK_TIMEOUT_SECONDS if timeout is None else timeout
        self._transport = transport  # 単体テストで通信を代役に差し替えるための口

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
            transport=self._transport,
            headers={API_KEY_HEADER: self._api_key},
        )

    async def send(self, writeback: dict[str, Any]) -> CrmResult:
        """書き戻し1件を CRM に送る。writeback は action・ticket_id・idempotency_key・payload を持つ"""
        if not self._base_url or not self._api_key:
            return CrmResult(ok=False, error="CRM の接続先が未設定です（.env の CRM_WRITEBACK_API_KEY）")
        action = writeback["action"]
        path = f"/crm/tickets/{int(writeback['ticket_id'])}"
        headers = {IDEMPOTENCY_HEADER: writeback["idempotency_key"]}
        try:
            async with self._client() as client:
                if action == ACTION_UPSERT:
                    res = await client.put(path, json=writeback["payload"], headers=headers)
                elif action == ACTION_WITHDRAW:
                    res = await client.post(path + "/withdraw", json=writeback["payload"], headers=headers)
                else:
                    return CrmResult(ok=False, error=f"未対応の操作です: {action}")
        except httpx.TimeoutException:
            return CrmResult(ok=False, error=f"CRM の応答が {self._timeout:g} 秒以内に返りませんでした")
        except httpx.HTTPError as e:
            # 接続拒否など通信の失敗。例外の型名だけを残す（文面に URL 以外の情報が混ざるのを避ける）
            return CrmResult(ok=False, error=f"CRM に接続できません（{type(e).__name__}）")

        if action == ACTION_WITHDRAW and res.status_code == 404:
            # 取り消す相手が CRM に無い（登録が届いていなかった）。有効な記録が無い状態は達成済みなので成功として扱う
            return CrmResult(ok=True, error="CRM に対象の記録がありません（取り消し不要）")
        if res.status_code not in (200, 201):
            return CrmResult(ok=False, error=f"CRM が HTTP {res.status_code} を返しました")
        try:
            body = res.json()
            return CrmResult(ok=True, crm_record_id=str(body["crm_record_id"]), replayed=bool(body.get("replayed")))
        except (ValueError, KeyError, TypeError):
            return CrmResult(ok=False, error="CRM の応答の形が想定と違います（crm_record_id がありません）")

    async def list_records(self) -> list[dict[str, Any]]:
        """CRM 側の記録の全件を返す（突き合わせ用）。読めなければ CrmUnavailableError"""
        try:
            async with self._client() as client:
                res = await client.get("/crm/tickets")
        except httpx.HTTPError as e:
            raise CrmUnavailableError(f"CRM に接続できません（{type(e).__name__}）") from e
        if res.status_code != 200:
            raise CrmUnavailableError(f"CRM が HTTP {res.status_code} を返しました")
        return list(res.json()["records"])


async def deliver(writeback: dict[str, Any], crm: CrmClient, store: WritebackStore) -> CrmResult:
    """書き戻し1件を送り、結果を書き戻しの記録に残す。入口（/decision）と再送スクリプトの両方が使う"""
    result = await crm.send(writeback)
    if result.ok:
        store.mark_writeback_sent(writeback["id"], result.crm_record_id)
        logger.info(
            "crm writeback sent",
            writeback_id=writeback["id"],
            ticket_id=writeback["ticket_id"],
            action=writeback["action"],
            replayed=result.replayed,
        )
    else:
        store.mark_writeback_failed(writeback["id"], result.error)
        logger.error(
            "crm writeback failed",
            writeback_id=writeback["id"],
            ticket_id=writeback["ticket_id"],
            action=writeback["action"],
            error=result.error,
        )
    return result
