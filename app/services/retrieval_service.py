"""検索係（簡易RAG）。過去チケットとナレッジ記事を埋め込みで検索する。
根拠：02_要件定義/簡易RAG_仕様.md 3・4・5章

流れ：JSON を読む → 文書ごとに本文のハッシュを取る → キャッシュに無い・変わった文書だけ
埋め込み API を呼ぶ → キャッシュを保存 → 問合せ文を埋め込み → 余弦類似度で上位k件。

数値ライブラリは使わない（R6）。文書は50件程度で線形走査で足りる。
埋め込み API が失敗しても例外を上げず空を返す（回答案生成は根拠なしで続行し、根拠照合のガードが働く）。
"""

import hashlib
import json
from pathlib import Path
from typing import Callable, Optional

from loguru import logger

from app.core.config import settings
from app.core.similarity import top_k

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
EmbedFn = Callable[[list[str]], list[list[float]]]


def _doc_text(doc: dict) -> str:
    """埋め込み対象の文。件名＋本文（チケットの解決サマリは含めない。問合せ同士の近さで探すため）"""
    return f"{doc.get('title', '')}\n{doc.get('content', '')}"


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()


class RetrievalService:
    def __init__(
        self,
        data_dir: Optional[Path] = None,
        cache_path: Optional[Path] = None,
        embed_fn: Optional[EmbedFn] = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self.cache_path = Path(cache_path) if cache_path else self.data_dir / "embeddings_cache.json"
        self.model = settings.EMBEDDING_MODEL
        self._embed_fn = embed_fn or self._openai_embed
        self.tickets: list[dict] = json.loads((self.data_dir / "past_tickets.json").read_text(encoding="utf-8"))
        self.articles: list[dict] = json.loads((self.data_dir / "knowledge_articles.json").read_text(encoding="utf-8"))
        self._vectors: dict[str, list[float]] = {}  # id -> ベクトル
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
        """キャッシュを読み、無い・変わった文書だけ埋め込みを計算して保存する"""
        if self._index_ready:
            return
        cache = {"model": self.model, "items": {}}
        if self.cache_path.exists():
            try:
                loaded = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if loaded.get("model") == self.model:
                    cache = loaded
            except json.JSONDecodeError:
                logger.warning("埋め込みキャッシュが壊れているため作り直します", path=str(self.cache_path))

        docs = self.tickets + self.articles
        todo: list[tuple[str, str, str]] = []  # (id, hash, text)
        for d in docs:
            text = _doc_text(d)
            h = _hash(text)
            cached = cache["items"].get(d["id"])
            if cached and cached.get("hash") == h:
                self._vectors[d["id"]] = cached["vector"]
            else:
                todo.append((d["id"], h, text))

        if todo:
            logger.info("埋め込みを計算します", count=len(todo), model=self.model)
            vectors = self._embed_fn([t for _, _, t in todo])
            for (doc_id, h, _), vec in zip(todo, vectors, strict=False):
                self._vectors[doc_id] = vec
                cache["items"][doc_id] = {"hash": h, "vector": vec}
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(cache), encoding="utf-8")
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

    def _search(self, docs: list[dict], query: str, k: Optional[int]) -> list[dict]:
        k = k if k is not None else settings.RETRIEVAL_TOP_K
        # 2026-09-06 修正(M4): 索引構築～結果組み立てまで全体を try に入れる。
        # 例えばキャッシュが古く次元数が食い違っている場合、top_k 内の計算で例外が飛ぶことがあるが、
        # そのケースも「検索失敗時は空を返す」という既定の挙動に合わせる。
        try:
            self._ensure_index()
            qvec = self._embed_query(query)
            items = [(d["id"], self._vectors[d["id"]]) for d in docs if d["id"] in self._vectors]
            by_id = {d["id"]: d for d in docs}
            out = []
            for doc_id, sim in top_k(qvec, items, k=k, min_similarity=settings.RETRIEVAL_MIN_SIMILARITY):
                doc = dict(by_id[doc_id])
                doc["similarity"] = round(sim, 3)
                out.append(doc)
            return out
        except Exception as e:
            logger.warning("検索に失敗したため結果は空にします", error=str(e))
            return []

    def search_tickets(self, query: str, k: Optional[int] = None) -> list[dict]:
        return self._search(self.tickets, query, k)

    def search_articles(self, query: str, k: Optional[int] = None) -> list[dict]:
        return self._search(self.articles, query, k)

    def search(self, query: str) -> dict:
        return {"tickets": self.search_tickets(query), "articles": self.search_articles(query)}
