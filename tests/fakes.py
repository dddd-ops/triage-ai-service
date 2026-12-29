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
        self.writebacks: list[dict[str, Any]] = []  # 書き戻しの記録（第3期-3）。本物の crm_writebacks 表に当たる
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

    def insert_conversation(
        self, analysis_id: str, ticket_title: str, ticket_content: str, result: dict, ticket_id: int = 0
    ) -> None:
        self.conversations[analysis_id] = {
            "ticket_title": ticket_title,
            "ticket_content": ticket_content,
            "result": result,
            "ticket_id": ticket_id,
        }

    def insert_decision(self, record: dict[str, Any]) -> None:
        """監査ログに1件追加する（record_decision の前半。会話ログに無い ID は本物と同じ例外）"""
        if record["analysis_id"] not in self.conversations:
            raise UnknownAnalysisError(record["analysis_id"])
        self.decisions.append(dict(record))

    def record_decision(self, record: dict[str, Any], plan: Any = None) -> dict[str, Any]:
        """本物（DbStore.record_decision）と同じ順序：判定を追加 → 問合せ番号を引く → 計画 → 古い未送信を置き換え済みに → 追加"""
        self.insert_decision(record)
        decision_id = len(self.decisions)
        ticket_id = self.conversations[record["analysis_id"]]["ticket_id"]
        writeback = None
        if plan is not None:
            of_ticket = [w for w in self.writebacks if w["ticket_id"] == ticket_id]
            planned = plan(decision_id, ticket_id, of_ticket[-1] if of_ticket else None)
            if planned is not None:
                for w in of_ticket:
                    if w["status"] in ("pending", "failed"):
                        w["status"], w["payload"] = "superseded", None
                writeback = {
                    "id": len(self.writebacks) + 1,
                    "decision_id": decision_id,
                    "analysis_id": record["analysis_id"],
                    "ticket_id": ticket_id,
                    "action": planned["action"],
                    "idempotency_key": planned["idempotency_key"],
                    "payload_hash": planned["payload_hash"],
                    "payload": planned["payload"],
                    "status": "pending",
                    "crm_record_id": "",
                    "attempts": 0,
                    "last_error": "",
                }
                self.writebacks.append(writeback)
        return {"decision_id": decision_id, "ticket_id": ticket_id, "writeback": writeback}

    def _unsent(self, writeback_id: int) -> dict[str, Any] | None:
        for w in self.writebacks:
            if w["id"] == writeback_id and w["status"] in ("pending", "failed"):
                return w
        return None

    def mark_writeback_sent(self, writeback_id: int, crm_record_id: str) -> None:
        w = self._unsent(writeback_id)
        if w:
            w.update(
                status="sent", crm_record_id=crm_record_id, payload=None, last_error="", attempts=w["attempts"] + 1
            )

    def mark_writeback_failed(self, writeback_id: int, error: str) -> None:
        w = self._unsent(writeback_id)
        if w:
            w.update(status="failed", last_error=error, attempts=w["attempts"] + 1)

    def list_unsent_writebacks(self) -> list[dict]:
        return [dict(w) for w in self.writebacks if w["status"] in ("pending", "failed")]
