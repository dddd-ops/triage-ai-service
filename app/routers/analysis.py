from fastapi import APIRouter, HTTPException, Depends
from app.models.schemas import AnalysisRequest, AnalysisResult
from app.services.openai_service import OpenAIService
from app.services.mcp_gateway_service import MCPGatewayService
from app.services.context_enrichment_service import ContextEnrichmentService
from app.agents.orchestrator import AgentOrchestrator
from loguru import logger
import uuid


router = APIRouter()


def get_orchestrator() -> AgentOrchestrator:
    """Orchestratorの依存性注入"""
    openai_service = OpenAIService()
    mcp_gateway = MCPGatewayService()
    context_enrichment = ContextEnrichmentService(mcp_gateway)

    return AgentOrchestrator(
        openai_service=openai_service,
        mcp_gateway=mcp_gateway,
        context_enrichment=context_enrichment
    )


@router.post("/analysis", response_model=AnalysisResult)
async def run_analysis(
    payload: AnalysisRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator)
) -> AnalysisResult:
    """
    AI分析実行（自律型AIエージェントシステム使用）

    - MCP経由でコンテキスト情報を収集
    - タスク実行エージェントで分析
    - 品質評価エージェントで評価
    - 問題があればフィードバックループで再実行
    """
    try:
        # 自律型AI分析を実行
        result = await orchestrator.run_autonomous_analysis(
            ticket_id=payload.ticket_id,
            ticket_title="Sample Ticket",  # 実際の実装では、DBから取得
            ticket_content="Sample content",  # 実際の実装では、DBから取得
            user_email="user@example.com",  # 実際の実装では、DBから取得
            analysis_types=payload.analysis_types,
            category=None,
            priority="medium",
            max_retries=3
        )

        # 結果をAnalysisResult形式に変換
        if result["status"] == "completed":
            # 各分析タイプの結果を抽出
            extracted_results = {}
            for analysis_type, analysis_data in result["results"].items():
                if analysis_data.get("success"):
                    extracted_results[analysis_type] = analysis_data.get("result", {})

            return AnalysisResult(
                job_id=result["orchestration_id"],
                status="completed",
                results=extracted_results
            )
        else:
            raise HTTPException(status_code=500, detail=result.get("error", "Analysis failed"))

    except Exception as e:
        logger.exception("analysis failed")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/analysis/autonomous", response_model=dict)
async def run_autonomous_analysis_detailed(
    payload: AnalysisRequest,
    orchestrator: AgentOrchestrator = Depends(get_orchestrator)
) -> dict:
    """
    自律型AI分析実行（詳細結果付き）

    品質評価結果やリトライ情報を含む詳細な結果を返す
    """
    try:
        result = await orchestrator.run_autonomous_analysis(
            ticket_id=payload.ticket_id,
            ticket_title="Sample Ticket",
            ticket_content="Sample content",
            user_email="user@example.com",
            analysis_types=payload.analysis_types,
            category=None,
            priority="medium",
            max_retries=3
        )

        return result

    except Exception as e:
        logger.exception("autonomous analysis failed")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analysis/stats")
async def get_analysis_stats(
    orchestrator: AgentOrchestrator = Depends(get_orchestrator)
) -> dict:
    """エージェント実行統計を取得"""
    return orchestrator.get_execution_stats()
