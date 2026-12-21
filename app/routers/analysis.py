from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from loguru import logger

from app.agents.orchestrator import AgentOrchestrator
from app.core.audit_log import append_decision, build_decision_record
from app.models.schemas import AnalysisRequest, AnalysisResult, DecisionRequest, DecisionResult
from app.services.context_enrichment_service import ContextEnrichmentService
from app.services.db_store import DbStore, Store, StoreUnavailableError, UnknownAnalysisError
from app.services.mcp_gateway_service import MCPGatewayService
from app.services.openai_service import OpenAIService

router = APIRouter()

# 2026-12-13 第3期-1（No.37）: 要求に件名・本文・メールが無いときの従来値。
# 旧来の呼び出し（ticket_id と analysis_types だけ）の結果を変えないために残す。
_DEFAULT_TITLE = "Sample Ticket"
_DEFAULT_CONTENT = "Sample content"
_DEFAULT_EMAIL = "user@example.com"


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


def _log_conversation(store: Store, analysis_id: str, fields: dict, result: dict) -> None:
    """分析1回につき会話ログを1件残す（第3期-2）。件名・本文は原文、メールアドレスは残さない。

    保持の条件は docs/データ層_設計メモ.md 3章 ⑩（架空データの間は期限なし）。
    """
    store.insert_conversation(analysis_id, fields["ticket_title"], fields["ticket_content"], jsonable_encoder(result))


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
                store, result["orchestration_id"], fields, {"results": extracted_results, "quality": quality}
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
            _log_conversation(store, result["orchestration_id"], fields, result)
        return result

    except Exception as e:
        logger.exception("autonomous analysis failed")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/analysis/{analysis_id}/decision", response_model=DecisionResult)
async def record_decision(
    analysis_id: str, payload: DecisionRequest, store: Store = Depends(get_store)
) -> DecisionResult:
    """担当者の承認／差し戻しを監査ログ（DB の audit_decisions 表）に1件残す（第3期-1・No.79／第3期-2・No.80）。

    書き先は app/core/audit_log.py の append_decision() に閉じ込めている（第3期-3 で CRM への書き戻しを足す）。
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
    try:
        destination = append_decision(record, store)
    except UnknownAnalysisError as e:
        raise HTTPException(
            status_code=404, detail="この analysis_id の分析の記録がありません。分析をやり直してください"
        ) from e
    except StoreUnavailableError as e:
        raise HTTPException(status_code=503, detail="DB に接続できません。判定は記録されていません") from e
    logger.info("decision recorded", analysis_id=analysis_id, decision=payload.decision, edited=payload.edited)
    return DecisionResult(
        analysis_id=analysis_id,
        decision=payload.decision,
        recorded_at=record["recorded_at"],
        audit_log_path=destination,
    )


@router.get("/analysis/stats")
async def get_analysis_stats(orchestrator: AgentOrchestrator = Depends(get_orchestrator)) -> dict:
    """エージェント実行統計を取得"""
    return orchestrator.get_execution_stats()
