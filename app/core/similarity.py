"""余弦類似度と上位k件の抽出。純粋 Python（numpy 不使用）。
検索対象は50件程度なので線形走査で十分（簡易RAG_仕様.md 5章）。
"""

from math import sqrt
from typing import Sequence


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """2つのベクトルの余弦類似度（-1.0〜1.0）。どちらかがゼロベクトルなら 0.0。"""
    if len(a) != len(b):
        raise ValueError(f"次元が一致しません: {len(a)} != {len(b)}")
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = sqrt(sum(x * x for x in a))
    norm_b = sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def top_k(
    query_vec: Sequence[float],
    items: list[tuple[str, Sequence[float]]],
    k: int,
    min_similarity: float,
) -> list[tuple[str, float]]:
    """(id, ベクトル) の一覧から、問合せベクトルに近い順に最大 k 件の (id, 類似度) を返す。
    min_similarity 未満は「該当なし」として除外する（無関係な文書を根拠に渡さないため）。"""
    scored = [(item_id, cosine_similarity(query_vec, vec)) for item_id, vec in items]
    scored = [s for s in scored if s[1] >= min_similarity]
    scored.sort(key=lambda s: s[1], reverse=True)
    return scored[:k]
