"""
Context Enrichment Service - チケットコンテキストの収集と統合
MCP経由で外部データ（CRM、請求、ナレッジベース）を取得し、AI分析用のコンテキストを構築
"""

import asyncio
from typing import Optional
from loguru import logger

from app.core.config import settings
from app.services.mcp_gateway_service import MCPGatewayService, MCPRequest
from app.services.retrieval_service import RetrievalService
from app.models.context_schemas import (
    EnrichedTicketContext,
    TicketContext,
    CustomerContext,
    BillingContext,
    KnowledgeContext,
    SimilarTicketInfo
)


class ContextEnrichmentService:
    """コンテキスト収集サービス"""

    def __init__(self, mcp_gateway: MCPGatewayService, retrieval: Optional[RetrievalService] = None):
        self.mcp_gateway = mcp_gateway
        self.logger = logger
        # 2026-09-06 簡易RAG：既定（RETRIEVAL_MODE=local）は自前の埋め込み検索。mcp のときだけ外部MCP
        self.retrieval: Optional[RetrievalService] = None
        if settings.RETRIEVAL_MODE == "local":
            self.retrieval = retrieval or RetrievalService()

    async def enrich_ticket_context(
        self,
        ticket_id: int,
        ticket_title: str,
        ticket_content: str,
        user_email: str,
        category: Optional[str] = None,
        priority: str = "medium"
    ) -> EnrichedTicketContext:
        """
        チケットコンテキストを強化（MCP経由で外部データを収集）

        Args:
            ticket_id: チケットID
            ticket_title: チケットタイトル
            ticket_content: チケット内容
            user_email: ユーザーメールアドレス
            category: カテゴリ（オプション）
            priority: 優先度

        Returns:
            EnrichedTicketContext: 強化されたコンテキスト情報
        """
        self.logger.info("Enriching ticket context with MCP data", ticket_id=ticket_id, user_email=user_email)

        # 基本チケット情報
        ticket_context = TicketContext(
            id=ticket_id,
            title=ticket_title,
            content=ticket_content,
            category=category,
            priority=priority,
            user_email=user_email
        )

        # 2026-09-06 修正(I2a): 文書側の埋め込みが「件名＋本文」（_doc_text）なので、
        # 検索（retrieval）に使う問合せ側も件名＋本文に揃える（仕様5章・非対称埋め込みの解消）。
        # ※ ticket_context 等に渡す ticket_content 自体は変更しない（検索専用の文字列）。
        query_text = f"{ticket_title}\n{ticket_content}"

        # 並行してMCPデータを取得
        customer_context, billing_context, knowledge_context = await self._fetch_mcp_data_parallel(
            user_email, query_text, category
        )

        # 類似チケット検索（ナレッジベース経由または内部DB）
        similar_tickets = await self._find_similar_tickets(query_text, category)

        enriched_context = EnrichedTicketContext(
            ticket=ticket_context,
            customer_context=customer_context,
            billing_context=billing_context,
            knowledge_context=knowledge_context,
            similar_tickets=similar_tickets
        )

        self.logger.info(
            "Ticket context enriched",
            ticket_id=ticket_id,
            customer_data_available=bool(customer_context.profile),
            billing_data_available=bool(billing_context.subscription_status),
            knowledge_articles_count=len(knowledge_context.relevant_articles),
            similar_tickets_count=len(similar_tickets)
        )

        return enriched_context

    async def _fetch_mcp_data_parallel(
        self,
        user_email: str,
        ticket_content: str,
        category: Optional[str]
    ) -> tuple[CustomerContext, BillingContext, KnowledgeContext]:
        """並行してMCPデータを取得"""
        import asyncio

        # 並行実行
        customer_task = self._fetch_customer_context(user_email)
        billing_task = self._fetch_billing_context(user_email)
        knowledge_task = self._fetch_knowledge_context(ticket_content, category)

        customer_context, billing_context, knowledge_context = await asyncio.gather(
            customer_task,
            billing_task,
            knowledge_task,
            return_exceptions=True
        )

        # エラーハンドリング（例外が発生した場合は空のコンテキストを返す）
        if isinstance(customer_context, Exception):
            self.logger.warning("Failed to fetch customer context", error=str(customer_context))
            customer_context = CustomerContext()

        if isinstance(billing_context, Exception):
            self.logger.warning("Failed to fetch billing context", error=str(billing_context))
            billing_context = BillingContext()

        if isinstance(knowledge_context, Exception):
            self.logger.warning("Failed to fetch knowledge context", error=str(knowledge_context))
            knowledge_context = KnowledgeContext()

        return customer_context, billing_context, knowledge_context

    async def _fetch_customer_context(self, user_email: str) -> CustomerContext:
        """CRMから顧客情報を取得"""
        try:
            # CRM顧客情報取得
            response = await self.mcp_gateway.execute_request(
                "crm_system",
                MCPRequest(
                    method="GET",
                    resource=f"/customers/{user_email}",
                    parameters={"include": ["profile", "contract", "interactions"]}
                )
            )

            if not response.success or not response.data:
                return CustomerContext()

            data = response.data

            # プロフィール情報の構築
            profile = None
            if "profile" in data:
                profile = {
                    "name": data["profile"].get("name", ""),
                    "company": data["profile"].get("company", ""),
                    "tier": data["profile"].get("tier", "standard"),
                    "total_tickets": data["profile"].get("total_tickets", 0),
                    "satisfaction_score": data["profile"].get("satisfaction_score", 0.0),
                    "preferred_channel": data["profile"].get("preferred_channel", "email"),
                    "interaction_history": data.get("interactions", [])
                }

            # 契約情報の構築
            contract = None
            if "contract" in data:
                contract = {
                    "plan_name": data["contract"].get("plan_name", ""),
                    "support_level": data["contract"].get("support_level", "standard"),
                    "features": data["contract"].get("features", [])
                }

            return CustomerContext(profile=profile, contract=contract)

        except Exception as e:
            self.logger.error("Error fetching customer context", error=str(e))
            return CustomerContext()

    async def _fetch_billing_context(self, user_email: str) -> BillingContext:
        """請求システムから請求情報を取得"""
        try:
            # 顧客の請求情報取得
            response = await self.mcp_gateway.execute_request(
                "billing_system",
                MCPRequest(
                    method="GET",
                    resource=f"/customers/{user_email}",
                    parameters={"include": ["subscription", "invoices", "payment_issues"]}
                )
            )

            if not response.success or not response.data:
                return BillingContext()

            data = response.data

            # サブスクリプション状態
            subscription_status = data.get("subscription", {}).get("status")

            # 支払い問題
            payment_issues = data.get("payment_issues", [])

            # 最近の請求書
            recent_invoices = data.get("recent_invoices", [])

            # チケット作成可能か（サブスクリプションが有効か）
            can_create_ticket = subscription_status in ["active", "trialing"]

            return BillingContext(
                subscription_status=subscription_status,
                payment_issues=payment_issues,
                recent_invoices=recent_invoices,
                can_create_ticket=can_create_ticket
            )

        except Exception as e:
            self.logger.error("Error fetching billing context", error=str(e))
            return BillingContext()

    async def _fetch_knowledge_context(
        self,
        ticket_content: str,
        category: Optional[str]
    ) -> KnowledgeContext:
        """ナレッジベースから関連記事を取得"""
        if self.retrieval is not None:
            articles = await asyncio.to_thread(self.retrieval.search_articles, ticket_content)
            return KnowledgeContext(relevant_articles=articles)
        try:
            # ナレッジベース検索
            search_response = await self.mcp_gateway.execute_request(
                "knowledge_base",
                MCPRequest(
                    method="POST",
                    resource="/search",
                    parameters={
                        "query": ticket_content,
                        "category": category,
                        "limit": 10
                    }
                )
            )

            relevant_articles = []
            if search_response.success and search_response.data:
                relevant_articles = search_response.data.get("articles", [])

            # 人気記事取得（カテゴリ別）
            popular_response = await self.mcp_gateway.execute_request(
                "knowledge_base",
                MCPRequest(
                    method="GET",
                    resource="/articles/popular",
                    parameters={
                        "category": category,
                        "limit": 5
                    }
                )
            )

            popular_solutions = []
            if popular_response.success and popular_response.data:
                popular_solutions = popular_response.data.get("articles", [])

            # カテゴリ提案（関連記事から抽出）
            suggested_categories = list(set([
                article.get("category") for article in relevant_articles
                if article.get("category")
            ]))

            return KnowledgeContext(
                relevant_articles=relevant_articles,
                popular_solutions=popular_solutions,
                suggested_categories=suggested_categories
            )

        except Exception as e:
            self.logger.error("Error fetching knowledge context", error=str(e))
            return KnowledgeContext()

    async def _find_similar_tickets(
        self,
        ticket_content: str,
        category: Optional[str]
    ) -> list[SimilarTicketInfo]:
        """
        類似チケット検索
        （実際の実装では、内部データベースやベクトル検索を使用）
        """
        if self.retrieval is not None:
            hits = await asyncio.to_thread(self.retrieval.search_tickets, ticket_content)
            return [
                SimilarTicketInfo(
                    id=h["id"], title=h["title"], content=h.get("content", ""), category=h.get("category"),
                    resolution_summary=h.get("resolution_summary"),
                    resolution_time_hours=h.get("resolution_time_hours"),
                    similarity_score=h["similarity"],
                )
                for h in hits
            ]
        try:
            # ナレッジベース経由で類似チケット検索
            response = await self.mcp_gateway.execute_request(
                "knowledge_base",
                MCPRequest(
                    method="POST",
                    resource="/tickets/similar",
                    parameters={
                        "content": ticket_content,
                        "category": category,
                        "limit": 5
                    }
                )
            )

            if not response.success or not response.data:
                return []

            similar_tickets = []
            for ticket_data in response.data.get("tickets", []):
                similar_tickets.append(SimilarTicketInfo(
                    id=str(ticket_data.get("id", "")),
                    title=ticket_data.get("title", ""),
                    resolution_summary=ticket_data.get("resolution_summary"),
                    resolution_time_hours=ticket_data.get("resolution_time_hours"),
                    similarity_score=ticket_data.get("similarity_score", 0.0)
                ))

            return similar_tickets

        except Exception as e:
            self.logger.warning("Error finding similar tickets", error=str(e))
            return []
