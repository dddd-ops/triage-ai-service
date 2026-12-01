"""
LangGraph Workflow - LangGraphによるワークフロー管理
自律型AIエージェントシステムのワークフローをLangGraphで管理
"""

from typing import Dict, Any, List, Optional, TypedDict
from datetime import datetime
from loguru import logger

from langgraph.graph import StateGraph, END

from app.models.agent_schemas import Task, TaskResult, QualityCriteria, Evaluation, AgentFeedback
from app.models.context_schemas import EnrichedTicketContext


class AgentWorkflowState(TypedDict):
    """エージェントワークフローの状態"""
    # 入力データ
    ticket_id: int
    ticket_title: str
    ticket_content: str
    user_email: str
    analysis_type: str
    analysis_types: List[str]
    category: Optional[str]
    priority: str
    max_retries: int
    quality_criteria: Optional[QualityCriteria]

    # ワークフロー状態
    orchestration_id: str
    current_analysis_type: str
    retry_count: int
    last_feedback: Optional[AgentFeedback]

    # 先に済んだ分析の結果（回答案が期待トーン・手順の要否を決めるのに使う・No.64・65）
    analysis_results: Optional[Dict[str, Any]]

    # 中間結果
    enriched_context: Optional[EnrichedTicketContext]
    task: Optional[Task]
    task_result: Optional[TaskResult]
    evaluation: Optional[Evaluation]

    # 最終結果
    results: Dict[str, Any]
    status: str  # "in_progress", "completed", "failed"
    error: Optional[str]

    # メタデータ
    execution_logs: List[Dict[str, Any]]
    start_time: float
    total_execution_time_ms: Optional[int]


class LangGraphWorkflow:
    """LangGraphによるワークフロー管理"""

    def __init__(
        self,
        task_executor,
        quality_evaluator,
        context_enrichment
    ):
        self.task_executor = task_executor
        self.quality_evaluator = quality_evaluator
        self.context_enrichment = context_enrichment
        self.logger = logger

        # ワークフローグラフの構築
        self.workflow = self._build_workflow()

    def _build_workflow(self) -> StateGraph:
        """ワークフローグラフを構築"""
        workflow = StateGraph(AgentWorkflowState)

        # ノードの追加
        workflow.add_node("execute_task", self._execute_task_node)
        workflow.add_node("evaluate_quality", self._evaluate_quality_node)
        workflow.add_node("check_quality", self._check_quality_node)
        workflow.add_node("generate_feedback", self._generate_feedback_node)
        workflow.add_node("finalize_result", self._finalize_result_node)

        # エッジの定義
        workflow.set_entry_point("execute_task")

        # タスク実行 → 品質評価
        workflow.add_edge("execute_task", "evaluate_quality")

        # 品質評価 → 品質チェック（条件分岐）
        workflow.add_edge("evaluate_quality", "check_quality")

        # 品質チェックの条件分岐
        workflow.add_conditional_edges(
            "check_quality",
            self._should_retry,
            {
                "retry": "generate_feedback",
                "pass": "finalize_result",
                "fail": "finalize_result"
            }
        )

        # フィードバック生成 → タスク実行（再試行）
        workflow.add_edge("generate_feedback", "execute_task")

        # 最終化 → 終了
        workflow.add_edge("finalize_result", END)

        return workflow.compile()


    async def _execute_task_node(self, state: AgentWorkflowState) -> AgentWorkflowState:
        """タスク実行ノード"""
        self.logger.info(
            "LangGraph: Executing task",
            analysis_type=state["current_analysis_type"],
            retry_count=state.get("retry_count", 0)
        )

        try:
            # タスクの作成
            # enriched_contextがPydanticモデルの場合はdictに変換
            context_dict = None
            if state.get("enriched_context"):
                enriched_ctx = state["enriched_context"]
                if hasattr(enriched_ctx, "model_dump"):
                    context_dict = enriched_ctx.model_dump()
                elif hasattr(enriched_ctx, "dict"):
                    context_dict = enriched_ctx.dict()
                elif isinstance(enriched_ctx, dict):
                    context_dict = enriched_ctx
                else:
                    # フォールバック: 空のdict
                    context_dict = {}

            # 先に済んだ分析の結果を回答案へ渡す（司令塔から受け取る・No.64・65）
            if state.get("analysis_results"):
                context_dict = dict(context_dict or {})
                context_dict["analysis_results"] = state["analysis_results"]

            task = Task(
                id=f"{state['orchestration_id']}_{state['current_analysis_type']}_attempt_{state.get('retry_count', 0)}",
                type=state["current_analysis_type"],
                ticket_id=state["ticket_id"],
                ticket_title=state["ticket_title"],
                ticket_content=state["ticket_content"],
                context=context_dict,
                ai_model=None,
                temperature=0.0
            )

            state["task"] = task

            # タスク実行
            task_result = await self.task_executor.execute_task(
                task,
                state.get("last_feedback")
            )

            state["task_result"] = task_result
            state["execution_logs"].append({
                "node": "execute_task",
                "status": "completed" if task_result.success else "failed",
                "task_id": task.id,
                "timestamp": datetime.utcnow().isoformat()
            })

        except Exception as e:
            self.logger.error("LangGraph: Task execution failed", error=str(e))
            state["status"] = "failed"
            state["error"] = f"Task execution failed: {str(e)}"
            state["execution_logs"].append({
                "node": "execute_task",
                "status": "failed",
                "error": str(e),
                "timestamp": datetime.utcnow().isoformat()
            })

        return state

    async def _evaluate_quality_node(self, state: AgentWorkflowState) -> AgentWorkflowState:
        """品質評価ノード"""
        self.logger.info("LangGraph: Evaluating quality")

        try:
            if not state.get("task_result") or not state["task_result"].success:
                state["status"] = "failed"
                state["error"] = "Task execution failed, cannot evaluate"
                return state

            evaluation = await self.quality_evaluator.evaluate_result(
                state["task_result"],
                state.get("quality_criteria") or QualityCriteria(),
                state["current_analysis_type"],
                retry_count=state.get("retry_count", 0)
            )

            state["evaluation"] = evaluation
            state["execution_logs"].append({
                "node": "evaluate_quality",
                "status": "completed",
                "passed": evaluation.passed,
                "verdict": evaluation.verdict,
                "timestamp": datetime.utcnow().isoformat()
            })

        except Exception as e:
            self.logger.error("LangGraph: Quality evaluation failed", error=str(e))
            state["status"] = "failed"
            state["error"] = f"Quality evaluation failed: {str(e)}"

        return state

    async def _check_quality_node(self, state: AgentWorkflowState) -> AgentWorkflowState:
        """品質チェックノード（条件分岐用）"""
        # このノードは状態を変更せず、条件分岐の判定のみを行う
        return state

    def _should_retry(self, state: AgentWorkflowState) -> str:
        """再試行判定（2026-09-02 合否再設計）。
        再試行するのは evaluation.retryable のときだけ。それ以外は verdict に
        かかわらず結果を確定して渡す（不合格でも止めない・注記付きで渡す設計）。"""
        if state.get("status") == "failed":
            return "fail"
        evaluation = state.get("evaluation")
        if not evaluation:
            return "fail"
        if evaluation.retryable:
            return "retry"
        return "pass"  # ok も ok_with_notes もここ。注記は結果に載せて渡す

    async def _generate_feedback_node(self, state: AgentWorkflowState) -> AgentWorkflowState:
        """フィードバック生成ノード"""
        self.logger.info("LangGraph: Generating feedback for retry")

        try:
            feedback = self.quality_evaluator.create_feedback(
                state["task_result"],
                state["evaluation"],
                state["current_analysis_type"]
            )

            state["last_feedback"] = feedback
            state["retry_count"] = state.get("retry_count", 0) + 1

            state["execution_logs"].append({
                "node": "generate_feedback",
                "status": "completed",
                "retry_count": state["retry_count"],
                "timestamp": datetime.utcnow().isoformat()
            })

        except Exception as e:
            self.logger.error("LangGraph: Feedback generation failed", error=str(e))
            state["status"] = "failed"
            state["error"] = f"Feedback generation failed: {str(e)}"

        return state

    async def _finalize_result_node(self, state: AgentWorkflowState) -> AgentWorkflowState:
        """結果最終化ノード"""
        import time

        self.logger.info("LangGraph: Finalizing result")

        try:
            evaluation = state.get("evaluation")
            task_result = state.get("task_result")

            if state.get("status") == "failed":
                result_data = {
                    "success": False,
                    "error": state.get("error"),
                    "retry_count": state.get("retry_count", 0)
                }
            elif evaluation and evaluation.passed:
                result_data = {
                    "success": True,
                    "result": task_result.result if task_result else None,
                    "evaluation": {
                        "passed": True,
                        "score": evaluation.score
                    },
                    "quality": {
                        "verdict": evaluation.verdict,
                        "notes": [i.message for i in evaluation.critical_issues],
                        "hints": [i.message for i in evaluation.minor_issues],
                    },
                    "retry_count": state.get("retry_count", 0),
                    "execution_time_ms": task_result.execution_time_ms if task_result else None
                }
            else:
                # 品質評価が不合格（ok_with_notes）。再試行枠がなかった／修正不能だった場合はここに来る
                result_data = {
                    "success": True,
                    "result": task_result.result if task_result else None,
                    "evaluation": {
                        "passed": False,
                        "score": evaluation.score if evaluation else 0.0,
                        "issues": evaluation.issues if evaluation else [],
                        "feedback": evaluation.feedback if evaluation else None
                    },
                    "quality": {
                        "verdict": evaluation.verdict if evaluation else "ok_with_notes",
                        "notes": [i.message for i in evaluation.critical_issues] if evaluation else [],
                        "hints": [i.message for i in evaluation.minor_issues] if evaluation else [],
                    },
                    "retry_count": state.get("retry_count", 0),
                    "execution_time_ms": task_result.execution_time_ms if task_result else None,
                    "warning": "Quality criteria not fully met after max retries"
                }

            # 結果を保存
            if "results" not in state:
                state["results"] = {}
            state["results"][state["current_analysis_type"]] = result_data

            # 実行時間を計算
            if state.get("start_time"):
                state["total_execution_time_ms"] = int((time.time() - state["start_time"]) * 1000)

            state["status"] = "completed" if result_data.get("success") else "failed"

            state["execution_logs"].append({
                "node": "finalize_result",
                "status": "completed",
                "timestamp": datetime.utcnow().isoformat()
            })

        except Exception as e:
            self.logger.error("LangGraph: Result finalization failed", error=str(e))
            state["status"] = "failed"
            state["error"] = f"Result finalization failed: {str(e)}"

        return state

    async def run_analysis(
        self,
        ticket_id: int,
        ticket_title: str,
        ticket_content: str,
        user_email: str,
        analysis_type: str,
        enriched_context: Optional[EnrichedTicketContext] = None,
        category: Optional[str] = None,
        priority: str = "medium",
        max_retries: int = 3,
        quality_criteria: Optional[QualityCriteria] = None,
        analysis_results: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        LangGraphワークフローで分析を実行
        analysis_results: 先に済んだ分析の結果（司令塔が渡す。回答案の期待トーン・手順の要否に使う）

        Args:
            ticket_id: チケットID
            ticket_title: チケットタイトル
            ticket_content: チケット内容
            user_email: ユーザーメールアドレス
            analysis_type: 分析タイプ
            enriched_context: 既に収集されたコンテキスト（オプション）
            category: カテゴリ
            priority: 優先度
            max_retries: 最大再試行回数
            quality_criteria: 品質評価基準

        Returns:
            分析結果
        """
        import time
        import uuid

        orchestration_id = str(uuid.uuid4())
        start_time = time.time()

        # 初期状態の作成
        initial_state: AgentWorkflowState = {
            "ticket_id": ticket_id,
            "ticket_title": ticket_title,
            "ticket_content": ticket_content,
            "user_email": user_email,
            "analysis_type": analysis_type,
            "analysis_types": [analysis_type],
            "category": category,
            "priority": priority,
            "max_retries": max_retries,
            "quality_criteria": quality_criteria or QualityCriteria(),
            "orchestration_id": orchestration_id,
            "current_analysis_type": analysis_type,
            "retry_count": 0,
            "last_feedback": None,
            "analysis_results": dict(analysis_results) if analysis_results else None,
            "enriched_context": enriched_context.model_dump() if enriched_context and hasattr(enriched_context, "model_dump") else (enriched_context.dict() if enriched_context and hasattr(enriched_context, "dict") else enriched_context),  # 既に収集されたコンテキストをdict形式で保存
            "task": None,
            "task_result": None,
            "evaluation": None,
            "results": {},
            "status": "in_progress",
            "error": None,
            "execution_logs": [],
            "start_time": start_time,
            "total_execution_time_ms": None
        }

        try:
            # ワークフローを実行
            final_state = await self.workflow.ainvoke(initial_state)

            return {
                "orchestration_id": orchestration_id,
                "ticket_id": ticket_id,
                "status": final_state["status"],
                "results": final_state["results"],
                "metadata": {
                    "total_execution_time_ms": final_state.get("total_execution_time_ms"),
                    "retry_count": final_state.get("retry_count", 0),
                    "execution_logs": final_state.get("execution_logs", []),
                    "timestamp": datetime.utcnow().isoformat()
                }
            }

        except Exception as e:
            self.logger.error("LangGraph workflow failed", error=str(e))
            return {
                "orchestration_id": orchestration_id,
                "ticket_id": ticket_id,
                "status": "failed",
                "error": str(e),
                "metadata": {
                    "total_execution_time_ms": int((time.time() - start_time) * 1000),
                    "timestamp": datetime.utcnow().isoformat()
                }
            }
