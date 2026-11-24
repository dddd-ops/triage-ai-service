from pydantic import BaseModel, ConfigDict
from typing import Literal, Dict, Any, Optional, List
from datetime import datetime


class Task(BaseModel):
    """タスク定義"""
    id: str
    type: Literal["classification", "sentiment", "urgency", "similar_tickets", "response_generation", "comprehensive"]
    ticket_id: int
    ticket_title: str
    ticket_content: str
    context: Optional[Dict[str, Any]] = None  # EnrichedTicketContext
    ai_model: Optional[str] = None
    temperature: float = 0.0
    max_tokens: Optional[int] = None


class TaskResult(BaseModel):
    """タスク実行結果"""
    # model_used という項目名が pydantic の予約接頭辞（model_）に当たるため、警告を止める宣言
    model_config = ConfigDict(protected_namespaces=())

    task_id: str
    success: bool
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    execution_time_ms: int
    tokens_used: Optional[int] = None
    model_used: Optional[str] = None
    timestamp: datetime = datetime.utcnow()
    metadata: Optional[Dict[str, Any]] = None  # 追加情報（元のチケット内容等）


class QualityCriteria(BaseModel):
    """品質評価基準"""
    min_confidence: float = 0.7
    require_reasoning: bool = True
    check_consistency: bool = True
    check_completeness: bool = True


class Issue(BaseModel):
    """評価の指摘1件。severityとfixableの線引きは 合否再設計_仕様.html の表が正"""
    message: str
    severity: Literal["critical", "minor"]
    fixable: bool = False  # 再試行で直る見込みがあるか（形式ミス・無効値のみTrue）


class Evaluation(BaseModel):
    """品質評価結果（2026-09-02 合否再設計）
    verdict: ok=そのまま渡せる / ok_with_notes=品質注記付きで渡す（「出さない」は無い）
    passed/issues は旧インターフェース互換のため残す。score は廃止（常にNone）"""
    verdict: Literal["ok", "ok_with_notes"] = "ok"
    critical_issues: List[Issue] = []
    minor_issues: List[Issue] = []
    retryable: bool = False
    passed: bool = True          # verdict == "ok" を設定する（互換用）
    score: Optional[float] = None  # 廃止。根拠のない数値を持たない
    issues: List[str] = []       # 互換用: critical+minor の message を並べる
    feedback: Optional[str] = None
    suggestions: List[str] = []


class AgentFeedback(BaseModel):
    """エージェント間のフィードバック"""
    from_agent: str  # "quality_evaluator"
    to_agent: str  # "task_executor"
    task_id: str
    passed: bool
    feedback_message: str
    specific_issues: List[str] = []
    suggested_improvements: List[str] = []


class AgentExecutionLog(BaseModel):
    """エージェント実行ログ"""
    agent_name: str
    task_id: str
    execution_id: str
    status: Literal["started", "completed", "failed", "retrying"]
    start_time: datetime
    end_time: Optional[datetime] = None
    duration_ms: Optional[int] = None
    metadata: Dict[str, Any] = {}
