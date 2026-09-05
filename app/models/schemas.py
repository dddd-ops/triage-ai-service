from pydantic import BaseModel, Field
from typing import Literal, List, Optional, Dict, Any


AnalysisType = Literal["classification", "sentiment", "urgency", "similar_tickets", "response_generation"]


class AnalysisRequest(BaseModel):
    ticket_id: int
    analysis_types: List[AnalysisType]
    force_reanalysis: bool = False
    ai_model: Optional[str] = None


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


class AnalysisResult(BaseModel):
    job_id: str
    status: Literal["queued", "processing", "completed", "failed"] = "completed"
    results: Dict[str, Any] = Field(default_factory=dict)
