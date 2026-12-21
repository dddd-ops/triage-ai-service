from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

AnalysisType = Literal["classification", "sentiment", "urgency", "similar_tickets", "response_generation"]


class AnalysisRequest(BaseModel):
    """分析要求。
    2026-12-13 第3期-1（No.37・79）: 問合せの件名・本文・顧客メールを要求で受け取れるようにした。
    未指定なら従来どおりの固定値（Sample Ticket / Sample content / user@example.com）で動き、
    既存の呼び出し結果は変わらない。画面（/ui）はこれらを埋めて呼ぶ。
    """

    ticket_id: int
    analysis_types: List[AnalysisType]
    force_reanalysis: bool = False
    ai_model: Optional[str] = None
    ticket_title: Optional[str] = None
    ticket_content: Optional[str] = None
    user_email: Optional[str] = None


class ClassificationResult(BaseModel):
    category: str
    confidence: float
    reasoning: Optional[str] = None


class SentimentResult(BaseModel):
    overall_score: float
    label: Literal["very_negative", "negative", "neutral", "positive", "very_positive"]


class UrgencyResult(BaseModel):
    score: float
    level: Literal["low", "medium", "high", "critical"]


class SimilarTicket(BaseModel):
    id: int
    ticket_number: str
    title: str
    similarity_score: float


class DecisionRequest(BaseModel):
    """担当者の判定（第3期-1・2026-12-13）。
    approved=この結果（編集後の回答案を含む）を業務の判断として採用した記録。顧客への送信ではない。
    rejected=AI の結果が業務上不適切だった記録（精度改善の材料）。理由を1行必須。再分析の依頼ではない。
    category・response_text は画面に表示していた内容。サーバーはハッシュだけを監査ログに残す。
    """

    decision: Literal["approved", "rejected"]
    reason: str = ""
    category: str = ""
    response_text: str = ""
    edited: bool = False


class DecisionResult(BaseModel):
    """判定の記録結果。audit_log_path は書き先の表示（第3期-2 から db:audit_decisions。項目は互換のため残す）"""

    analysis_id: str
    decision: Literal["approved", "rejected"]
    recorded_at: str
    audit_log_path: str


class AnalysisResult(BaseModel):
    """分析結果。results は分析タイプごとの出力（従来どおり）。
    2026-12-13 第3期-1: quality を追加（タイプごとの verdict・notes（致命）・hints（軽微）・retry_count）。
    画面が評価器の注記と再試行回数を出すために足した。既存項目は変えていない。
    """

    job_id: str
    status: Literal["queued", "processing", "completed", "failed"] = "completed"
    results: Dict[str, Any] = Field(default_factory=dict)
    quality: Dict[str, Any] = Field(default_factory=dict)
