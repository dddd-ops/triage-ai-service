from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from loguru import logger

from app.agents.orchestrator import AgentOrchestrator
from app.core.audit_log import build_decision_record, record_decision
from app.core.crm_writeback import ACTION_UPSERT
from app.models.schemas import AnalysisRequest, AnalysisResult, DecisionRequest, DecisionResult
from app.services.context_enrichment_service import ContextEnrichmentService
from app.services.crm_client import CrmClient, deliver
from app.services.db_store import DbStore, Store, StoreUnavailableError, UnknownAnalysisError
from app.services.mcp_gateway_service import MCPGatewayService
from app.services.openai_service import OpenAIService

router = APIRouter()

# 2026-12-13 第3期-1（No.37）: 要求に件名・本文・メールが無いときの従来値。
# 旧来の呼び出し（ticket_id と analysis_types だけ）の結果を変えないために残す。
_DEFAULT_TITLE = "Sample Ticket"
_DEFAULT_CONTENT = "Sample content"
_DEFAULT_EMAIL = "user@example.com"

# 2026-12-26 第3期-3（No.81）: 会話ログに残す問合せ番号の上限（DB の bigint の最大値）
_MAX_TICKET_ID = 9223372036854775807


def _ticket_number(ticket_id: int) -> int:
    """要求の ticket_id を、会話ログに残す問合せ番号にする。1 以上で DB に入る範囲ならそのまま、それ以外は 0（不明）。

    ticket_id は第3期-2 まで保存していなかった項目で、旧来の呼び出しは任意の整数を送ってくる。
    範囲外の値で会話ログの保存を失敗させない（分析の費用を使ったあとで 500 にしない）ため、不明として扱う。
    """
    return ticket_id if 0 < ticket_id <= _MAX_TICKET_ID else 0


def _ticket_fields(payload: AnalysisRequest) -> dict:
    """要求ボディから司令塔に渡す件名・本文・メールを決める。未指定の項目は従来の固定値"""
    return {
        "ticket_title": payload.ticket_title or _DEFAULT_TITLE,
        "ticket_content": payload.ticket_content or _DEFAULT_CONTENT,
        "user_email": payload.user_email or _DEFAULT_EMAIL,
    }


def get_orchestrator() -> AgentOrchestrator:
    """Orchestratorの依存性注入"""
    openai_service = OpenAIService()
    mcp_gateway = MCPGatewayService()
    context_enrichment = ContextEnrichmentService(mcp_gateway)

    return AgentOrchestrator(
        openai_service=openai_service, mcp_gateway=mcp_gateway, context_enrichment=context_enrichment
    )


def get_store() -> Store:
    """保存係（DB）の依存性注入。単体テストはここをメモリ上の代役に差し替える"""
    return DbStore()


def _require_store(store: Store) -> None:
    """DB に接続できることを、司令塔（LLM）を呼ぶ前に確かめる。つながらなければ 503。

    会話ログを残せない分析は、あとで承認／差し戻しを記録できない。記録できない分析に API 料金を使わないため、先に止める。
    """
    try:
        store.ping()
    except StoreUnavailableError as e:
        raise HTTPException(
            status_code=503, detail="DB に接続できません。docker compose で db を起動してください"
        ) from e


def get_crm_client() -> CrmClient:
    """CRM への送信係の依存性注入（第3期-3）。単体テストはここを代役に差し替える"""
    return CrmClient()


def _log_conversation(store: Store, analysis_id: str, fields: dict, result: dict, ticket_id: int) -> None:
    """分析1回につき会話ログを1件残す（第3期-2）。件名・本文は原文、メールアドレスは残さない。

    保持の条件は docs/データ層_設計メモ.md 3章 ⑩（架空データの間は期限なし）。
    2026-12-26 第3期-3: 問合せ番号（ticket_id）も残す。再分析しても同じ問合せとして追えるようにするため。
    """
    store.insert_conversation(
        analysis_id,
        fields["ticket_title"],
        fields["ticket_content"],
        jsonable_encoder(result),
        ticket_id=_ticket_number(ticket_id),
    )


@router.post("/analysis", response_model=AnalysisResult)
async def run_analysis(
    payload: AnalysisRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    store: Store = Depends(get_store),
) -> AnalysisResult:
    """
    AI分析実行（自律型AIエージェントシステム使用）

    - MCP経由でコンテキスト情報を収集
    - タスク実行エージェントで分析
    - 品質評価エージェントで評価
    - 問題があればフィードバックループで再実行
    - 結果を会話ログ（DB）に1件残す（第3期-2）
    """
    _require_store(store)
    fields = _ticket_fields(payload)
    try:
        # 自律型AI分析を実行（件名・本文・メールは要求ボディの値。無ければ従来の固定値。No.37）
        result = await orchestrator.run_autonomous_analysis(
            ticket_id=payload.ticket_id,
            **fields,
            analysis_types=payload.analysis_types,
            category=None,
            priority="medium",
            max_retries=3,
        )

        # 結果をAnalysisResult形式に変換
        if result["status"] == "completed":
            # 各分析タイプの結果を抽出
            extracted_results = {}
            quality = {}
            for analysis_type, analysis_data in result["results"].items():
                if analysis_data.get("success"):
                    extracted_results[analysis_type] = analysis_data.get("result", {})
                    # 評価器の注記と再試行回数（第3期-1 で画面に出すために追加。項目を足すだけ）
                    quality[analysis_type] = {
                        **(analysis_data.get("quality") or {}),
                        "retry_count": analysis_data.get("retry_count", 0),
                    }

            _log_conversation(
                store,
                result["orchestration_id"],
                fields,
                {"results": extracted_results, "quality": quality},
                payload.ticket_id,
            )
            return AnalysisResult(
                job_id=result["orchestration_id"], status="completed", results=extracted_results, quality=quality
            )
        else:
            raise HTTPException(status_code=500, detail=result.get("error", "Analysis failed"))

    except Exception as e:
        logger.exception("analysis failed")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/analysis/autonomous", response_model=dict)
async def run_autonomous_analysis_detailed(
    payload: AnalysisRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator),
    store: Store = Depends(get_store),
) -> dict:
    """
    自律型AI分析実行（詳細結果付き）

    品質評価結果やリトライ情報を含む詳細な結果を返す
    """
    _require_store(store)
    fields = _ticket_fields(payload)
    try:
        result = await orchestrator.run_autonomous_analysis(
            ticket_id=payload.ticket_id,
            **fields,
            analysis_types=payload.analysis_types,
            category=None,
            priority="medium",
            max_retries=3,
        )

        # 完了した分析だけ会話ログに残す（失敗時は相関ID が無いことがあるため）
        if result.get("status") == "completed" and result.get("orchestration_id"):
            _log_conversation(store, result["orchestration_id"], fields, result, payload.ticket_id)
        return result

    except Exception as e:
        logger.exception("autonomous analysis failed")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/analysis/{analysis_id}/decision", response_model=DecisionResult)
async def post_decision(
    analysis_id: str,
    payload: DecisionRequest,
    store: Store = Depends(get_store),
    crm: CrmClient = Depends(get_crm_client),
) -> DecisionResult:
    """担当者の承認／差し戻しを監査ログ（DB の audit_decisions 表）に1件残す（第3期-1・No.79／第3期-2・No.80）。

    書き先は app/core/audit_log.py の record_decision() に閉じ込めている。
    2026-12-26 第3期-3（No.81）: 承認は CRM に1件書き戻す（登録）。承認を差し戻しに訂正したときは取り消しを送る。
    初回の差し戻しと、問合せ番号が不明（0）の分析は送らない。CRM に届かなくても判定は記録済みとして 200 を返し、
    書き戻しだけ「失敗（再送待ち）」で残す（応答の writeback_status）。docs/書き戻し_設計メモ.md 2章 (d)(e)。
    差し戻しは理由が必須（空なら 422）。原文は残さず、表示していた分類と回答案のハッシュだけを記録する。
    2026-12-16 第3期-2: 会話ログに無い analysis_id は 404（相手のいない承認記録を作らない。
    従来はどんな ID でも記録していた。PM 承認済み・docs/データ層_設計メモ.md 4章）。DB に接続できなければ 503。
    応答の audit_log_path は項目を残し、値は書き先の表示（db:audit_decisions）。
    """
    reason = payload.reason.strip()
    if payload.decision == "rejected" and not reason:
        raise HTTPException(status_code=422, detail="差し戻しには理由（1行）が必要です")
    record = build_decision_record(
        analysis_id=analysis_id,
        decision=payload.decision,
        reason=reason,
        category=payload.category,
        response_text=payload.response_text,
        edited=payload.edited,
    )
    crm_fields = {"category": payload.category, "urgency": payload.urgency, "response_text": payload.response_text}
    try:
        outcome = record_decision(record, store, crm_fields)
    except UnknownAnalysisError as e:
        raise HTTPException(
            status_code=404, detail="この analysis_id の分析の記録がありません。分析をやり直してください"
        ) from e
    except StoreUnavailableError as e:
        raise HTTPException(status_code=503, detail="DB に接続できません。判定は記録されていません") from e
    logger.info("decision recorded", analysis_id=analysis_id, decision=payload.decision, edited=payload.edited)

    # ここから先は書き戻し。判定はすでに確定しているので、何が起きても 200 で返す
    writeback_status, crm_record_id = "not_applicable", ""
    if outcome.writeback is None:
        if payload.decision == "rejected":
            note = "差し戻しは CRM に送りません"
        elif outcome.ticket_id <= 0:
            note = "問合せ番号が無いため CRM には送っていません"
        else:
            note = ""
    else:
        try:
            result = await deliver(outcome.writeback, crm, store)
        except StoreUnavailableError:
            # 送信のあとで結果を DB に残せなかった。書き戻しの記録は未送信のまま残るので、再送で回収できる
            # （CRM は同じ冪等キーを1回分として扱う）
            logger.error("writeback result not saved", analysis_id=analysis_id)
            writeback_status = "failed"
            note = "送信の結果を記録できませんでした。判定は記録済みで、再送待ちです"
        else:
            if result.ok:
                writeback_status, crm_record_id = "sent", result.crm_record_id
                is_upsert = outcome.writeback["action"] == ACTION_UPSERT
                note = "CRM に登録しました" if is_upsert else "CRM の記録を取り消しにしました"
            else:
                writeback_status = "failed"
                note = f"CRM には未送信です（{result.error}）。判定は記録済みで、再送待ちです"
    return DecisionResult(
        analysis_id=analysis_id,
        decision=payload.decision,
        recorded_at=record["recorded_at"],
        audit_log_path=outcome.destination,
        writeback_status=writeback_status,
        crm_record_id=crm_record_id,
        writeback_note=note,
    )


@router.get("/analysis/stats")
async def get_analysis_stats(orchestrator: AgentOrchestrator = Depends(get_orchestrator)) -> dict:
    """エージェント実行統計を取得"""
    return orchestrator.get_execution_stats()
