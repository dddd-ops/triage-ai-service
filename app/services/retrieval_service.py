"""検索係（簡易RAG）。過去チケットとナレッジ記事を埋め込みで検索する。
根拠：02_要件定義/簡易RAG_仕様.md 3・4・5章

2026-12-16 第3期-2（No.80）: 読み元を JSON ファイルから DB（PostgreSQL＋pgvector）に変えた。
流れ：保存係から文書の件名・本文を読む → 文書ごとに本文のハッシュを取る → 保存済みの埋め込みと
ハッシュが違う・無い文書だけ埋め込み API を呼んで保存 → 問合せ文を埋め込み → DB が余弦類似度で上位k件を返す。

埋め込みを作り直す条件（docs/データ層_設計メモ.md 3章 ⑧）：本文（件名＋本文）が変わった文書だけ。
埋め込みモデル名が変わったら全件（保存はモデル名ごとなので、新しいモデルの分が無い＝全件が対象になる）。

埋め込み API や DB が失敗しても例外を上げず空を返す（回答案生成は根拠なしで続行し、根拠照合のガードが働く）。
"""

import hashlib
from typing import Callable, Optional

from loguru import logger

from app.core.config import settings
from app.services.db_store import DbStore, Store

EmbedFn = Callable[[list[str]], list[list[float]]]


def _doc_text(doc: dict) -> str:
    """埋め込み対象の文。件名＋本文（チケットの解決サマリは含めない。問合せ同士の近さで探すため）"""
    return f"{doc.get('title', '')}\n{doc.get('content', '')}"


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()


class RetrievalService:
    def __init__(self, store: Optional[Store] = None, embed_fn: Optional[EmbedFn] = None) -> None:
        self.store: Store = store or DbStore()
        self.model = settings.EMBEDDING_MODEL
        self._embed_fn = embed_fn or self._openai_embed
        self._index_ready = False
        # 2026-09-06 修正(I2b): 問合せ文の埋め込みをインスタンス内で1件だけ記憶する。
        # search() は tickets/articles の2回 _search を呼ぶが、同じ問合せ文を2回埋め込むのは無駄なため。
        self._query_cache: Optional[tuple[str, list[float]]] = None

    # ---- 埋め込み -------------------------------------------------------------
    def _openai_embed(self, texts: list[str]) -> list[list[float]]:
        """OpenAI 埋め込み API。まとめて1回で呼ぶ"""
        from openai import OpenAI

        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        res = client.embeddings.create(model=self.model, input=texts)
        return [d.embedding for d in res.data]

    def _ensure_index(self) -> None:
        """保存済みの埋め込みと本文のハッシュを比べ、無い・変わった文書だけ埋め込みを計算して保存する"""
        if self._index_ready:
            return
        saved = self.store.embedding_hashes(self.model)
        todo: list[tuple[str, str, str, str]] = []  # (kind, id, hash, text)
        for d in self.store.list_documents():
            text = _doc_text(d)
            h = _hash(text)
            if saved.get((d["kind"], d["id"])) != h:
                todo.append((d["kind"], d["id"], h, text))

        if todo:
            logger.info("埋め込みを計算します", count=len(todo), model=self.model)
            vectors = self._embed_fn([t for _, _, _, t in todo])
            self.store.upsert_embeddings(
                self.model,
                [(kind, doc_id, h, vec) for (kind, doc_id, h, _), vec in zip(todo, vectors, strict=True)],
            )
        self._index_ready = True

    # ---- 検索 -----------------------------------------------------------------
    def _embed_query(self, query: str) -> list[float]:
        """問合せ文の埋め込み。同じ問合せ文が続けて来た場合はインスタンス内のキャッシュを再利用する
        （search() は tickets/articles で2回 _search を呼ぶため、素朴に実装すると同じ文を2回埋め込んでしまう）"""
        if self._query_cache is not None and self._query_cache[0] == query:
            return self._query_cache[1]
        qvec = self._embed_fn([query])[0]
        self._query_cache = (query, qvec)
        return qvec

    def _search(self, kind: str, query: str, k: Optional[int]) -> list[dict]:
        k = k if k is not None else settings.RETRIEVAL_TOP_K
        # 2026-09-06 修正(M4): 索引構築～結果組み立てまで全体を try に入れる。
        # 埋め込み API の失敗も DB の接続失敗も「検索失敗時は空を返す」という既定の挙動に合わせる
        # （回答案は根拠なしで続行し、根拠照合のガードが働く。失敗の内容はログに残す）。
        try:
            self._ensure_index()
            qvec = self._embed_query(query)
            out = self.store.search(kind, self.model, qvec, k, settings.RETRIEVAL_MIN_SIMILARITY)
            for doc in out:
                doc["similarity"] = round(doc["similarity"], 3)
            return out
        except Exception as e:
            logger.warning("検索に失敗したため結果は空にします", error=str(e))
            return []

    def search_tickets(self, query: str, k: Optional[int] = None) -> list[dict]:
        return self._search("ticket", query, k)

    def search_articles(self, query: str, k: Optional[int] = None) -> list[dict]:
        return self._search("article", query, k)

    def search(self, query: str) -> dict:
        return {"tickets": self.search_tickets(query), "articles": self.search_articles(query)}
