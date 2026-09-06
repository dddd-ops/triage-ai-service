"""余弦類似度と上位k件抽出の単体テスト（API 不要）。"""
import math
import pytest
from app.core.similarity import cosine_similarity, top_k


def test_同じ向きは1():
    assert cosine_similarity([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]) == pytest.approx(1.0)


def test_直交は0():
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_ゼロベクトルは0で例外にしない():
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0


def test_次元が違えば例外():
    with pytest.raises(ValueError):
        cosine_similarity([1.0], [1.0, 2.0])


def test_top_kは降順で閾値未満を除きk件まで():
    q = [1.0, 0.0]
    items = [
        ("a", [1.0, 0.0]),      # 1.0
        ("b", [1.0, 1.0]),      # 0.707
        ("c", [0.0, 1.0]),      # 0.0 → 閾値未満
        ("d", [2.0, 0.5]),      # 0.970
    ]
    got = top_k(q, items, k=2, min_similarity=0.35)
    assert [g[0] for g in got] == ["a", "d"]
    assert got[0][1] == pytest.approx(1.0)
    assert got[1][1] == pytest.approx(2.0 / math.sqrt(4.25))


def test_top_kは該当なしなら空():
    assert top_k([1.0, 0.0], [("c", [0.0, 1.0])], k=3, min_similarity=0.35) == []
