"""
Agent Orchestrator - エージェント間の調整とフィードバックループ管理
自律型AIエージェントシステムの中核：タスク実行 → 品質評価 → フィードバック → 再実行
"""

import uuid
import time
from typing import Dict, Any, Optional, List
from datetime import datetime
from loguru import logger

from app.services.openai_service import OpenAIService
from app.services.mcp_gateway_service import MCPGatewayService
from app.services.context_enrichment_service import ContextEnrichmentService
from app.agents.task_executor_agent import TaskExecutorAgent
from app.agents.quality_evaluator_agent import QualityEvaluatorAgent
from app.models.agent_schemas import (
    Task, TaskResult, QualityCriteria, Evaluation, AgentFeedback, AgentExecutionLog
)
from app.models.context_schemas import EnrichedTicketContext
from app.core.config import settings


class AgentOrchestrator:
    """エージェント調整役 - 自律型AIシステムのオーケストレーション"""

    def __init__(
        self,
        openai_service: OpenAIService,
        mcp_gateway: MCPGatewayService,
        context_enrichment: ContextEnrichmentService,
        use_langgraph: Optional[bool] = None
    ):
        self.openai_service = openai_service
        self.mcp_gateway = mcp_gateway
        self.context_enrichment = context_enrichment

        # loggerを先に初期化
        self.logger = logger
        self.execution_logs: List[AgentExecutionLog] = []

        # エージェントの初期化
        self.task_executor = TaskExecutorAgent(openai_service)
        self.quality_evaluator = QualityEvaluatorAgent(openai_service)

        # LangGraph使用の判定（環境変数または引数で指定）
        self.use_langgraph = use_langgraph if use_langgraph is not None else settings.USE_LANGCHAIN

        # LangGraphワークフローの初期化（オプション）
        self.langgraph_workflow = None
        if self.use_langgraph:
            try:
                from app.agents.langgraph_workflow import LangGraphWorkflow
                self.langgraph_workflow = LangGraphWorkflow(
                    task_executor=self.task_executor,
                    quality_evaluator=self.quality_evaluator,
                    context_enrichment=self.context_enrichment
                )
                self.logger.info("LangGraph workflow initialized")
            except ImportError as e:
                self.logger.warning(f"LangGraph not available, using traditional workflow: {e}")
                self.use_langgraph = False
            except Exception as e:
                self.logger.warning(f"LangGraph workflow initialization failed, using traditional workflow: {e}")
                self.use_langgraph = False

    async def run_autonomous_analysis(
        self,
        ticket_id: int,
        ticket_title: str,
        ticket_content: str,
        user_email: str,
        analysis_types: List[str],
        category: Optional[str] = None,
        priority: str = "medium",
        max_retries: int = 3,
        quality_criteria: Optional[QualityCriteria] = None
    ) -> Dict[str, Any]:
        """
        自律型AI分析を実行

        Args:
            ticket_id: チケットID
            ticket_title: チケットタイトル
            ticket_content: チケット内容
            user_email: ユーザーメールアドレス
            analysis_types: 分析タイプのリスト
            category: カテゴリ（オプション）
            priority: 優先度
            max_retries: 最大再試行回数
            quality_criteria: 品質評価基準

        Returns:
            分析結果（すべての分析タイプの結果を含む）
        """
        orchestration_id = str(uuid.uuid4())
        start_time = time.time()

        self.logger.info(
            "Orchestrator started autonomous analysis",
            orchestration_id=orchestration_id,
            ticket_id=ticket_id,
            analysis_types=analysis_types
        )

        try:
            # ステップ1: コンテキスト収集（MCP経由）
            self._log_execution("orchestrator", orchestration_id, "started", "context_enrichment")
            enriched_context = await self.context_enrichment.enrich_ticket_context(
                ticket_id=ticket_id,
                ticket_title=ticket_title,
                ticket_content=ticket_content,
                user_email=user_email,
                category=category,
                priority=priority
            )
            self._log_execution("orchestrator", orchestration_id, "completed", "context_enrichment")

            # ステップ2: 各分析タイプに対して自律型分析を実行
            # 2026-12-02 No.64・65：回答案は分類・感情の結果（期待トーン・手順の要否）を使うので、
            # 要求順にかかわらず最後に回し、済んだ分析の結果を analysis_results として渡す
            results = {}
            analysis_results: Dict[str, Any] = {}
            ordered_types = sorted(analysis_types, key=lambda t: 1 if t == "response_generation" else 0)
            for analysis_type in ordered_types:
                # LangGraphワークフローを使用する場合
                if self.use_langgraph and self.langgraph_workflow:
                    try:
                        analysis_result = await self.langgraph_workflow.run_analysis(
                            ticket_id=ticket_id,
                            ticket_title=ticket_title,
                            ticket_content=ticket_content,
                            user_email=user_email,
                            analysis_type=analysis_type,
                            enriched_context=enriched_context,  # 既に収集されたコンテキストを渡す
                            category=category,
                            priority=priority,
                            max_retries=max_retries,
                            quality_criteria=quality_criteria or QualityCriteria(),
                            analysis_results=analysis_results,
                        )
                        # LangGraphの結果形式を既存の形式に変換
                        if analysis_result.get("status") == "completed":
                            result_data = analysis_result.get("results", {}).get(analysis_type, {})
                            results[analysis_type] = result_data
                        else:
                            results[analysis_type] = {
                                "success": False,
                                "error": analysis_result.get("error", "Unknown error"),
                                "retry_count": 0
                            }
                    except Exception as e:
                        self.logger.warning(f"LangGraph workflow failed, falling back to traditional workflow: {e}")
                        # フォールバック: 従来のワークフローを使用
                        analysis_result = await self._run_autonomous_single_analysis(
                            orchestration_id=orchestration_id,
                            ticket_id=ticket_id,
                            ticket_title=ticket_title,
                            ticket_content=ticket_content,
                            analysis_type=analysis_type,
                            enriched_context=enriched_context,
                            max_retries=max_retries,
                            quality_criteria=quality_criteria or QualityCriteria(),
                            analysis_results=analysis_results,
                        )
                        results[analysis_type] = analysis_result
                else:
                    # 従来のワークフローを使用
                    analysis_result = await self._run_autonomous_single_analysis(
                        orchestration_id=orchestration_id,
                        ticket_id=ticket_id,
                        ticket_title=ticket_title,
                        ticket_content=ticket_content,
                        analysis_type=analysis_type,
                        enriched_context=enriched_context,
                        max_retries=max_retries,
                        quality_criteria=quality_criteria or QualityCriteria(),
                        analysis_results=analysis_results,
                    )
                    results[analysis_type] = analysis_result

                # 済んだ分析の結果を、後に回る分析（回答案）へ渡す材料にする
                if results[analysis_type].get("success") and results[analysis_type].get("result"):
                    analysis_results[analysis_type] = results[analysis_type]["result"]

            total_time_ms = int((time.time() - start_time) * 1000)

            final_result = {
                "orchestration_id": orchestration_id,
                "ticket_id": ticket_id,
                "status": "completed",
                "results": results,
                "metadata": {
                    "total_execution_time_ms": total_time_ms,
                    "context_enriched": True,
                    "retry_counts": {k: v.get("retry_count", 0) for k, v in results.items()},
                    "timestamp": datetime.utcnow().isoformat()
                }
            }

            self.logger.info(
                "Orchestrator completed autonomous analysis",
                orchestration_id=orchestration_id,
                total_time_ms=total_time_ms
            )

            return final_result

        except Exception as e:
            total_time_ms = int((time.time() - start_time) * 1000)

            self.logger.error(
                "Orchestrator failed",
                orchestration_id=orchestration_id,
                error=str(e),
                total_time_ms=total_time_ms
            )

            return {
                "orchestration_id": orchestration_id,
                "ticket_id": ticket_id,
                "status": "failed",
                "error": str(e),
                "metadata": {
                    "total_execution_time_ms": total_time_ms,
                    "timestamp": datetime.utcnow().isoformat()
                }
            }

    async def _run_autonomous_single_analysis(
        self,
        orchestration_id: str,
        ticket_id: int,
        ticket_title: str,
        ticket_content: str,
        analysis_type: str,
        enriched_context: EnrichedTicketContext,
        max_retries: int,
        quality_criteria: QualityCriteria,
        analysis_results: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        単一の分析タイプに対して自律型分析を実行（フィードバックループ付き）
        analysis_results: 先に済んだ分析の結果（回答案が期待トーン・手順の要否を決めるのに使う・No.64・65）
        """
        task_id = str(uuid.uuid4())
        retry_count = 0
        last_feedback: Optional[AgentFeedback] = None

        while retry_count <= max_retries:
            try:
                # タスク定義の作成
                context = enriched_context.model_dump() if hasattr(enriched_context, "model_dump") else enriched_context.dict()
                if analysis_results:
                    context["analysis_results"] = analysis_results
                task = Task(
                    id=f"{task_id}_attempt_{retry_count}",
                    type=analysis_type,
                    ticket_id=ticket_id,
                    ticket_title=ticket_title,
                    ticket_content=ticket_content,
                    context=context,
                    ai_model=None,
                    temperature=0.0
                )

                # ステップ1: タスク実行エージェントで分析実行
                self._log_execution("task_executor", task.id, "started", f"analysis_type={analysis_type}")
                task_result = await self.task_executor.execute_task(task, last_feedback)
                self._log_execution("task_executor", task.id, "completed" if task_result.success else "failed", "")

                if not task_result.success:
                    if retry_count < max_retries:
                        retry_count += 1
                        self.logger.warning(
                            "Task execution failed, retrying",
                            task_id=task.id,
                            retry_count=retry_count,
                            error=task_result.error
                        )
                        continue
                    else:
                        return {
                            "success": False,
                            "error": task_result.error,
                            "retry_count": retry_count
                        }

                # ステップ2: 品質評価エージェントで結果を評価
                self._log_execution("quality_evaluator", task.id, "started", "")
                evaluation = await self.quality_evaluator.evaluate_result(
                    task_result, quality_criteria, analysis_type, retry_count=retry_count
                )
                self._log_execution("quality_evaluator", task.id, "completed", f"verdict={evaluation.verdict}")

                # ステップ3: 評価結果に基づく判断（2026-09-02 合否再設計）
                # 再試行するのは evaluation.retryable のときだけ。ok/ok_with_notesのどちらでも
                # 再試行不要ならそのまま結果を確定して渡す（不合格でも止めない・注記付きで渡す設計）
                if not evaluation.retryable:
                    self.logger.info(
                        "Quality evaluation finalized",
                        task_id=task.id,
                        verdict=evaluation.verdict,
                        retry_count=retry_count
                    )

                    return {
                        "success": True,
                        "result": task_result.result,
                        "evaluation": {
                            "passed": evaluation.passed,
                            "score": evaluation.score,
                            "issues": evaluation.issues,
                            "feedback": evaluation.feedback
                        },
                        "quality": {
                            "verdict": evaluation.verdict,
                            "notes": [i.message for i in evaluation.critical_issues],
                            "hints": [i.message for i in evaluation.minor_issues],
                        },
                        "retry_count": retry_count,
                        "execution_time_ms": task_result.execution_time_ms
                    }
                else:
                    # 再試行可能（致命かつ修正可能） → フィードバックを生成して再実行
                    last_feedback = self.quality_evaluator.create_feedback(
                        task_result, evaluation, analysis_type
                    )

                    retry_count += 1

                    self.logger.info(
                        "Quality evaluation retryable, retrying with feedback",
                        task_id=task.id,
                        issues=evaluation.issues,
                        retry_count=retry_count
                    )
                    continue

            except Exception as e:
                self.logger.error(
                    "Error in autonomous analysis",
                    task_id=task_id,
                    retry_count=retry_count,
                    error=str(e)
                )

                if retry_count < max_retries:
                    retry_count += 1
                    continue
                else:
                    return {
                        "success": False,
                        "error": str(e),
                        "retry_count": retry_count
                    }

        # ここに到達することは通常ないが、念のため
        return {
            "success": False,
            "error": "Unexpected end of retry loop",
            "retry_count": retry_count
        }

    def _log_execution(
        self,
        agent_name: str,
        task_id: str,
        status: str,
        metadata: str = ""
    ) -> None:
        """実行ログの記録"""
        log = AgentExecutionLog(
            agent_name=agent_name,
            task_id=task_id,
            execution_id=str(uuid.uuid4()),
            status=status,
            start_time=datetime.utcnow(),
            metadata={"metadata_str": metadata}
        )

        self.execution_logs.append(log)

        if len(self.execution_logs) > 1000:  # ログが多くなりすぎないように
            self.execution_logs = self.execution_logs[-500:]  # 最新500件を保持

    def get_execution_logs(self, limit: int = 100) -> List[AgentExecutionLog]:
        """実行ログの取得"""
        return self.execution_logs[-limit:]

    def get_execution_stats(self) -> Dict[str, Any]:
        """実行統計の取得"""
        total_executions = len(self.execution_logs)
        by_agent = {}
        by_status = {}

        for log in self.execution_logs:
            # エージェント別統計
            if log.agent_name not in by_agent:
                by_agent[log.agent_name] = {"total": 0, "completed": 0, "failed": 0}
            by_agent[log.agent_name]["total"] += 1
            if log.status == "completed":
                by_agent[log.agent_name]["completed"] += 1
            elif log.status == "failed":
                by_agent[log.agent_name]["failed"] += 1

            # ステータス別統計
            if log.status not in by_status:
                by_status[log.status] = 0
            by_status[log.status] += 1

        return {
            "total_executions": total_executions,
            "by_agent": by_agent,
            "by_status": by_status
        }
