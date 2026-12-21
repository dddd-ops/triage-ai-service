"""検索対象データ（過去チケット・ナレッジ記事）の整合テスト。
ID の重複・必須項目の欠け・カテゴリの逸脱を、コミット前に機械で止める。"""

import json
from pathlib import Path

from app.core.quality_config import QUALITY_THRESHOLDS

DATA = Path(__file__).resolve().parents[1] / "db" / "seed"  # 2026-12-16 第3期-2: 移行の元データ
VALID_CATEGORIES = set(QUALITY_THRESHOLDS["classification"]["valid_categories"])
TICKET_FIELDS = {
    "id",
    "title",
    "content",
    "category",
    "urgency",
    "customer_tier",
    "resolution_summary",
    "resolution_time_hours",
    "resolved_at",
}
ARTICLE_FIELDS = {"id", "title", "category", "content", "tags", "updated_at"}


def _load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_過去チケットは30件でIDが重複しない():
    tickets = _load("past_tickets.json")
    assert len(tickets) == 30
    ids = [t["id"] for t in tickets]
    assert len(set(ids)) == 30
    assert ids[0] == "T01" and ids[-1] == "T30"


def test_過去チケットの必須項目とカテゴリ():
    for t in _load("past_tickets.json"):
        assert TICKET_FIELDS <= set(t), t["id"]
        assert t["category"] in VALID_CATEGORIES, t["id"]
        assert t["urgency"] in {"low", "medium", "high", "critical"}, t["id"]
        assert t["title"] and t["content"] and t["resolution_summary"], t["id"]


def test_ナレッジ記事のIDが重複せず必須項目とカテゴリを満たす():
    articles = _load("knowledge_articles.json")
    assert len(articles) >= 12
    ids = [a["id"] for a in articles]
    assert len(set(ids)) == len(ids)
    for a in articles:
        assert ARTICLE_FIELDS <= set(a), a["id"]
        assert a["category"] in VALID_CATEGORIES, a["id"]
        assert a["title"] and a["content"], a["id"]


def test_サポート窓口の記事に電話番号がある():
    """R3 の「根拠あり」の対比に使う記事。無くなると動作確認の対比が成立しない"""
    articles = _load("knowledge_articles.json")
    contact = [a for a in articles if "窓口" in a["title"]]
    assert contact, "サポート窓口の案内 記事が必要"
    assert "0120-" in contact[0]["content"]
