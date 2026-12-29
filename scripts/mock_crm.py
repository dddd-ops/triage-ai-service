"""モックの CRM API（第3期-3・2026-12-26・No.81）。書き戻しの相手役で、本番には入れない。

ai-service とは別のプロセス・別のポートで動かす（外部システムは別に止まる・遅れる、を手元で試すため）。
起動（リポジトリ直下で。別のターミナルで）:
    .venv\\Scripts\\python.exe -m uvicorn scripts.mock_crm:app --host 127.0.0.1 --port 8090
止める: そのターミナルで Ctrl+C（「CRM が落ちている」状態になる）

再現すること（docs/書き戻し_設計メモ.md 2章 (a)）:
  認証      要求ヘッダ X-API-Key が .env の CRM_WRITEBACK_API_KEY と一致しなければ 401
  冪等      要求ヘッダ Idempotency-Key が処理済みなら、何も変えずに前回と同じ応答を返す（replayed=true）
  1問合せ1件  記録は問合せ番号（ticket_id）につき1件。再度の登録は上書きして版（revision）が上がる
  取り消し   記録は消さず、状態を withdrawn にする
  障害      POST /crm/_control で「次の N 回は 503」「次の N 回は保存したのに 503（応答だけ失われる）」「応答を遅らせる」

記録の置き場は ai-service の DB とは別の JSON ファイル（既定 logs/mock_crm_records.json。git の対象外）。
プロセスを止めても記録は残る。

エンドポイント:
  GET  /health
  PUT  /crm/tickets/{ticket_id}            登録（新規 201・上書き 200）
  POST /crm/tickets/{ticket_id}/withdraw   取り消し（記録が無ければ 404）
  GET  /crm/tickets                        全件
  GET  /crm/tickets/{ticket_id}            1件
  POST /crm/_control                       障害の設定（確認スクリプト用）
"""

import asyncio
import hmac
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import settings  # noqa: E402  API キーを .env から読むためだけに使う

DEFAULT_DATA_FILE = ROOT / "logs" / "mock_crm_records.json"


class UpsertBody(BaseModel):
    """登録の内容（ai-service の app/core/crm_writeback.py の build_upsert_payload と同じ項目）"""

    ticket_id: int
    analysis_id: str
    category: str = ""
    urgency: str = ""
    response_text: str = ""
    approved_at: str


class WithdrawBody(BaseModel):
    ticket_id: int
    analysis_id: str
    withdrawn_at: str


class ControlBody(BaseModel):
    """障害の設定。指定した項目だけ変える"""

    fail_next: int | None = None  # 次の N 回の書き込みを、保存せずに 503 にする
    lose_response_next: int | None = None  # 次の N 回の書き込みを、保存したうえで 503 にする
    delay_seconds: float | None = None  # 書き込みの応答をこの秒数だけ遅らせる


def create_app(data_file: Path | None = None, api_key: str | None = None) -> FastAPI:
    """モック CRM のアプリを作る。単体テストは data_file と api_key を渡して使う"""
    path = Path(data_file or os.getenv("MOCK_CRM_DATA_FILE") or DEFAULT_DATA_FILE)
    key = settings.CRM_WRITEBACK_API_KEY if api_key is None else api_key
    faults = {"fail_next": 0, "lose_response_next": 0, "delay_seconds": 0.0}
    app = FastAPI(title="Mock CRM", version="1.0.0")

    def load() -> dict[str, Any]:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return {"records": {}, "processed": {}}

    def save(data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def require_key(x_api_key: str = Header(default="")) -> None:
        # キーが未設定のモックは、どの要求も通さない（空どうしの一致で通ってしまうのを防ぐ）
        if not key or not hmac.compare_digest(x_api_key.encode("utf-8"), key.encode("utf-8")):
            raise HTTPException(status_code=401, detail="API キーが違います")

    def now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    async def write(idempotency_key: str, apply: Any) -> JSONResponse:
        """書き込み1回の共通処理：遅延 → 503 の再現 → 冪等キーの確認 → 反映と保存"""
        if not idempotency_key:
            raise HTTPException(status_code=400, detail="Idempotency-Key ヘッダが必要です")
        if faults["delay_seconds"] > 0:
            await asyncio.sleep(faults["delay_seconds"])
        if faults["fail_next"] > 0:
            faults["fail_next"] -= 1
            raise HTTPException(status_code=503, detail="一時的に利用できません（再現した障害）")
        data = load()
        done = data["processed"].get(idempotency_key)
        if done is not None:
            return JSONResponse(status_code=200, content={**done["body"], "replayed": True})
        status_code, body = apply(data)
        data["processed"][idempotency_key] = {"status_code": status_code, "body": body}
        save(data)
        if faults["lose_response_next"] > 0:
            faults["lose_response_next"] -= 1
            raise HTTPException(status_code=503, detail="保存後に応答を返せませんでした（再現した障害）")
        return JSONResponse(status_code=status_code, content={**body, "replayed": False})

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.put("/crm/tickets/{ticket_id}", dependencies=[Depends(require_key)])
    async def upsert(ticket_id: int, body: UpsertBody, idempotency_key: str = Header(default="")) -> JSONResponse:
        if body.ticket_id != ticket_id:
            raise HTTPException(status_code=422, detail="パスと本文の問合せ番号が違います")

        def apply(data: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            old = data["records"].get(str(ticket_id))
            record = {
                **body.model_dump(),
                "crm_record_id": f"CRM-{ticket_id}",
                "status": "active",
                "revision": (old["revision"] + 1) if old else 1,
                "withdrawn_at": "",
                "updated_at": now(),
            }
            data["records"][str(ticket_id)] = record
            return (200 if old else 201), {"crm_record_id": record["crm_record_id"], "revision": record["revision"]}

        return await write(idempotency_key, apply)

    @app.post("/crm/tickets/{ticket_id}/withdraw", dependencies=[Depends(require_key)])
    async def withdraw(ticket_id: int, body: WithdrawBody, idempotency_key: str = Header(default="")) -> JSONResponse:
        def apply(data: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            record = data["records"].get(str(ticket_id))
            if record is None:
                raise HTTPException(status_code=404, detail="この問合せ番号の記録がありません")
            record.update(status="withdrawn", withdrawn_at=body.withdrawn_at, updated_at=now())
            record["revision"] += 1
            return 200, {"crm_record_id": record["crm_record_id"], "revision": record["revision"]}

        return await write(idempotency_key, apply)

    @app.get("/crm/tickets", dependencies=[Depends(require_key)])
    async def list_records() -> dict[str, Any]:
        records = load()["records"]
        return {"records": [records[k] for k in sorted(records, key=int)]}

    @app.get("/crm/tickets/{ticket_id}", dependencies=[Depends(require_key)])
    async def get_record(ticket_id: int) -> dict[str, Any]:
        record = load()["records"].get(str(ticket_id))
        if record is None:
            raise HTTPException(status_code=404, detail="この問合せ番号の記録がありません")
        return record

    @app.post("/crm/_control", dependencies=[Depends(require_key)])
    async def control(body: ControlBody) -> dict[str, Any]:
        for name, value in body.model_dump(exclude_none=True).items():
            faults[name] = value
        return dict(faults)

    return app


app = create_app()
