"""司令塔が、済んだ分析（分類・感情など）の結果を回答案の Task.context["analysis_results"] に渡し、
回答案を最後に回すことの検証（No.64・65 の前提）。LLM は呼ばず、実行係と評価係を代役にする。"""

import asyncio

from app.agents.langgraph_workflow import LangGraphWorkflow
from app.agents.orchestrator import AgentOrchestrator
from app.models.agent_schemas import Evaluation, TaskResult

RESULTS = {
    "classification": {"category": "how_to", "confidence": 0.9, "flags": [], "reasoning": "r"},
    "sentiment": {"overall_score": -0.4, "label": "negative", "key_concerns": []},
    "response_generation": {
        "response": "本文" * 60,
        "tone": "empathetic",
        "steps": ["s"],
        "confidence": 0.9,
        "sources": [],
    },
}


class _Executor:
    """実行係の代役。受け取った Task をそのまま記録する"""

    def __init__(self):
        self.tasks = []

    async def execute_task(self, task, feedback=None):
        self.tasks.append(task)
        return TaskResult(
            task_id=task.id,
            success=True,
            result=dict(RESULTS[task.type]),
            execution_time_ms=1,
            metadata={"task_type": task.type, "ticket_content": task.ticket_content},
        )


class _Evaluator:
    async def evaluate_result(self, task_result, criteria, task_type, retry_count=0):
        return Evaluation(verdict="ok")


class _Context:
    """収集係が返す EnrichedTicketContext の代役（司令塔は model_dump() で dict にする）"""

    def model_dump(self):
        return {"customer_context": {}, "similar_tickets": []}


class _Enrichment:
    async def enrich_ticket_context(self, **kwargs):
        return _Context()


def _orchestrator(use_langgraph):
    orch = AgentOrchestrator(
        openai_service=None, mcp_gateway=None, context_enrichment=_Enrichment(), use_langgraph=use_langgraph
    )
    orch.task_executor = _Executor()
    orch.quality_evaluator = _Evaluator()
    if use_langgraph:
        orch.langgraph_workflow = LangGraphWorkflow(orch.task_executor, orch.quality_evaluator, orch.context_enrichment)
    return orch


def _run(orch, types):
    return asyncio.run(
        orch.run_autonomous_analysis(
            ticket_id=1,
            ticket_title="件名",
            ticket_content="本文",
            user_email="u@example.com",
            analysis_types=types,
            max_retries=1,
        )
    )


def test_従来経路_回答案は最後に回り分類と感情の結果を受け取る():
    orch = _orchestrator(use_langgraph=False)
    res = _run(orch, ["response_generation", "classification", "sentiment"])
    assert res["status"] == "completed"
    tasks = orch.task_executor.tasks
    assert [t.type for t in tasks] == ["classification", "sentiment", "response_generation"]
    handed = tasks[-1].context["analysis_results"]
    assert handed["classification"]["category"] == "how_to"
    assert handed["sentiment"]["label"] == "negative"
    assert "analysis_results" not in (tasks[0].context or {})  # 分類は先頭なので受け取るものが無い


def test_LangGraph経路_回答案は分類と感情の結果を受け取る():
    orch = _orchestrator(use_langgraph=True)
    res = _run(orch, ["classification", "sentiment", "response_generation"])
    assert res["status"] == "completed"
    tasks = orch.task_executor.tasks
    assert [t.type for t in tasks] == ["classification", "sentiment", "response_generation"]
    handed = tasks[-1].context["analysis_results"]
    assert handed["classification"]["category"] == "how_to"
    assert handed["sentiment"]["label"] == "negative"


def test_回答案だけを頼んだときはanalysis_resultsが空():
    orch = _orchestrator(use_langgraph=False)
    _run(orch, ["response_generation"])
    assert orch.task_executor.tasks[-1].context.get("analysis_results", {}) == {}
