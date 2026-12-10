"""検索係の単体テスト。埋め込み関数を差し替え、OpenAI API を呼ばずに
キャッシュの働きと検索の順序を確認する。"""

import json

from app.services.retrieval_service import RetrievalService

# 「単語が含まれるか」を次元にした偽の埋め込み。API の代わり
VOCAB = ["ログイン", "請求", "CSV", "電話", "解約"]


def fake_embed(texts):
    return [[1.0 if w in t else 0.0 for w in VOCAB] for t in texts]


def _write_data(tmp_path):
    tickets = [
        {
            "id": "T01",
            "title": "ログインできない",
            "content": "ログインで認証エラー",
            "category": "tech_trouble",
            "urgency": "high",
            "customer_tier": "standard",
            "resolution_summary": "再設定で解決",
            "resolution_time_hours": 1.0,
            "resolved_at": "2026-07-01",
        },
        {
            "id": "T02",
            "title": "請求金額について",
            "content": "請求が2倍",
            "category": "billing",
            "urgency": "high",
            "customer_tier": "premium",
            "resolution_summary": "重複請求を訂正",
            "resolution_time_hours": 4.0,
            "resolved_at": "2026-07-02",
        },
    ]
    articles = [
        {
            "id": "KB-001",
            "title": "ログインできない場合",
            "content": "ログインの手順",
            "category": "tech_trouble",
            "tags": [],
            "updated_at": "2026-06-01",
        },
        {
            "id": "KB-002",
            "title": "電話窓口",
            "content": "電話 0120-456-789",
            "category": "other",
            "tags": [],
            "updated_at": "2026-06-01",
        },
    ]
    (tmp_path / "past_tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "knowledge_articles.json").write_text(json.dumps(articles, ensure_ascii=False), encoding="utf-8")


def test_検索は類似度の高い順で閾値未満を返さない(tmp_path):
    _write_data(tmp_path)
    svc = RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=fake_embed)
    got = svc.search_tickets("ログインの問題", k=3)
    assert [g["id"] for g in got] == ["T01"]
    assert got[0]["similarity"] == 1.0
    assert svc.search_articles("電話番号を教えて")[0]["id"] == "KB-002"


def test_無関係な問合せは該当なし(tmp_path):
    _write_data(tmp_path)
    svc = RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=fake_embed)
    assert svc.search("今日の天気") == {"tickets": [], "articles": []}


def test_キャッシュがあれば文書の埋め込みを再計算しない(tmp_path):
    _write_data(tmp_path)
    calls = []

    def counting_embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    svc1 = RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=counting_embed)
    svc1.search_tickets("ログイン")
    assert calls == [4, 1]  # 文書4件を1回でまとめて変換 ＋ 問合せ1件
    svc2 = RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=counting_embed)
    svc2.search_tickets("ログイン")
    assert calls == [4, 1, 1]  # 2回目は問合せの1件だけ


def test_本文が変わった文書だけ再計算する(tmp_path):
    _write_data(tmp_path)
    calls = []

    def counting_embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=counting_embed).search_tickets("x")
    data = json.loads((tmp_path / "past_tickets.json").read_text(encoding="utf-8"))
    data[0]["content"] = "ログインで認証エラー（追記）"
    (tmp_path / "past_tickets.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=counting_embed).search_tickets("x")
    assert calls == [4, 1, 1, 1]  # 初回: 文書4件＋問合せ1件 / 2回目: 変わった1件＋問合せ1件


def test_問合せの埋め込みはsearch内で1回だけ(tmp_path):
    """search() は search_tickets と search_articles を両方呼ぶが、同じ問合せ文を
    2回埋め込むのは無駄（I2b）。インスタンス内メモにより問合せ埋め込みは1回だけになる。"""
    _write_data(tmp_path)
    calls = []

    def counting_embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    svc = RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=counting_embed)
    svc.search("ログイン")
    assert calls == [4, 1]  # 文書4件を1回でまとめて変換 ＋ 問合せ1件（tickets/articles共用）


def test_埋め込みが失敗したら空を返して止まらない(tmp_path):
    _write_data(tmp_path)

    def broken(texts):
        raise RuntimeError("API down")

    svc = RetrievalService(data_dir=tmp_path, cache_path=tmp_path / "cache.json", embed_fn=broken)
    assert svc.search("ログイン") == {"tickets": [], "articles": []}
