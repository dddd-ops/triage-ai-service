from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class CustomerContext(BaseModel):
    """顧客コンテキスト情報"""

    profile: Optional[Dict[str, Any]] = None  # name, company, tier, total_tickets, satisfaction_score
    contract: Optional[Dict[str, Any]] = None  # plan_name, support_level, features


class BillingContext(BaseModel):
    """請求コンテキスト情報"""

    subscription_status: Optional[str] = None
    payment_issues: List[str] = []
    recent_invoices: List[Dict[str, Any]] = []
    can_create_ticket: bool = True


class KnowledgeContext(BaseModel):
    """ナレッジベースコンテキスト情報"""

    relevant_articles: List[Dict[str, Any]] = []
    popular_solutions: List[Dict[str, Any]] = []
    suggested_categories: List[str] = []


class TicketContext(BaseModel):
    """チケット基本情報"""

    id: int
    title: str
    content: str
    category: Optional[str] = None
    priority: str
    user_email: str


class SimilarTicketInfo(BaseModel):
    """類似チケット情報（2026-09-06 簡易RAG：id を文字列化し content・category を追加）"""

    id: str
    title: str
    content: str = ""
    category: Optional[str] = None
    resolution_summary: Optional[str] = None
    resolution_time_hours: Optional[float] = None
    similarity_score: float


class EnrichedTicketContext(BaseModel):
    """強化されたチケットコンテキスト（MCPデータ統合後）"""

    ticket: TicketContext
    customer_context: CustomerContext
    billing_context: BillingContext
    knowledge_context: KnowledgeContext
    similar_tickets: List[SimilarTicketInfo] = []
