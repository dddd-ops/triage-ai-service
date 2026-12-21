"""単体テスト用の代役（DB を使わない保存係）。

本物（app/services/db_store.py の DbStore）と同じ呼び出し口を持ち、中身はメモリ上の辞書。
CI には DB が無いため、tests/ ではこの代役だけを使う（設計メモ 2章 (e)）。
"""

from typing import Any

from app.core.similarity import top_k
from app.services.db_store import UnknownAnalysisError


class FakeStore:
    """メモリ上の保存係。検索は既存の純粋ロジック（similarity.top_k）で計算する"""

    def __init__(self, tickets: list[dict] | None = None, articles: list[dict] | None = None) -> None:
        self.docs: dict[str, list[dict]] = {"ticket": list(tickets or []), "article": list(articles or [])}
        self.vectors: dict[tuple[str, str, str], tuple[str, list[float]]] = {}  # (model, kind, id) -> (hash, vec)
        self.conversations: dict[str, dict[str, Any]] = {}
        self.decisions: list[dict[str, Any]] = []
        self.ping_calls = 0

    def ping(self) -> None:
        self.ping_calls += 1

    def list_documents(self) -> list[dict]:
        return [
            {"kind": kind, "id": d["id"], "title": d["title"], "content": d["content"]}
            for kind in ("ticket", "article")
            for d in self.docs[kind]
        ]

    def embedding_hashes(self, model: str) -> dict[tuple[str, str], str]:
        return {(kind, doc_id): h for (m, kind, doc_id), (h, _) in self.vectors.items() if m == model}

    def upsert_embeddings(self, model: str, rows: list[tuple[str, str, str, list[float]]]) -> None:
        for kind, doc_id, content_hash, vector in rows:
            self.vectors[(model, kind, doc_id)] = (content_hash, vector)

    def search(self, kind: str, model: str, query_vec: list[float], k: int, min_similarity: float) -> list[dict]:
        by_id = {d["id"]: d for d in self.docs[kind]}
        items = [(doc_id, vec) for (m, kd, doc_id), (_, vec) in self.vectors.items() if m == model and kd == kind]
        out = []
        for doc_id, sim in top_k(query_vec, items, k=k, min_similarity=min_similarity):
            doc = dict(by_id[doc_id])
            doc["similarity"] = sim
            out.append(doc)
        return out

    def insert_conversation(self, analysis_id: str, ticket_title: str, ticket_content: str, result: dict) -> None:
        self.conversations[analysis_id] = {
            "ticket_title": ticket_title,
            "ticket_content": ticket_content,
            "result": result,
        }

    def insert_decision(self, record: dict[str, Any]) -> None:
        if record["analysis_id"] not in self.conversations:
            raise UnknownAnalysisError(record["analysis_id"])
        self.decisions.append(dict(record))
