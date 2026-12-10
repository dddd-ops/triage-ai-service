"""収集係が local モードで検索係を使い、MCP を呼ばないことの確認（API 不要）。"""

import asyncio

from app.services.context_enrichment_service import ContextEnrichmentService


class FakeRetrieval:
    def search_tickets(self, query, k=None):
        return [
            {
                "id": "T07",
                "title": "CSVエクスポートのやり方",
                "content": "集計結果をCSVで",
                "category": "how_to",
                "resolution_summary": "出力メニューを案内",
                "resolution_time_hours": 1.0,
                "similarity": 0.71,
            }
        ]

    def search_articles(self, query, k=None):
        return [
            {
                "id": "KB-005",
                "title": "データエクスポート方法",
                "content": "1. 設定→データ管理",
                "category": "how_to",
                "tags": [],
                "updated_at": "2026-06-01",
                "similarity": 0.66,
            }
        ]


class FakeGateway:
    async def execute_request(self, *a, **kw):
        raise AssertionError("local モードでは MCP を呼ばない")


def test_localモードでは検索係の結果が型に入る(monkeypatch):
    from app.core import config

    monkeypatch.setattr(config.settings, "RETRIEVAL_MODE", "local")
    svc = ContextEnrichmentService(FakeGateway(), retrieval=FakeRetrieval())
    kc = asyncio.run(svc._fetch_knowledge_context("CSVを出したい", None))
    st = asyncio.run(svc._find_similar_tickets("CSVを出したい", None))
    assert kc.relevant_articles[0]["id"] == "KB-005"
    assert kc.relevant_articles[0]["similarity"] == 0.66
    assert st[0].id == "T07" and st[0].similarity_score == 0.71
    assert st[0].resolution_summary == "出力メニューを案内"
