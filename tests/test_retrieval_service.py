"""検索係の単体テスト。埋め込み関数と保存係を差し替え、OpenAI API も DB も使わずに
埋め込みの作り直し条件と検索の順序を確認する。

2026-12-16 第3期-2（No.80）: 読み元が JSON ファイルから保存係（DB）に変わったため、
一時フォルダの JSON の代わりにメモリ上の代役（tests/fakes.py の FakeStore）を渡す。確かめる内容は変えていない。
"""

from app.core.config import settings
from app.services.retrieval_service import RetrievalService
from tests.fakes import FakeStore

# 「単語が含まれるか」を次元にした偽の埋め込み。API の代わり
VOCAB = ["ログイン", "請求", "CSV", "電話", "解約"]


def fake_embed(texts):
    return [[1.0 if w in t else 0.0 for w in VOCAB] for t in texts]


def _store() -> FakeStore:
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
    return FakeStore(tickets, articles)


def test_検索は類似度の高い順で閾値未満を返さない():
    svc = RetrievalService(store=_store(), embed_fn=fake_embed)
    got = svc.search_tickets("ログインの問題", k=3)
    assert [g["id"] for g in got] == ["T01"]
    assert got[0]["similarity"] == 1.0
    assert got[0]["resolution_summary"] == "再設定で解決"  # 文書の項目はそのまま返る
    assert svc.search_articles("電話番号を教えて")[0]["id"] == "KB-002"


def test_類似度は小数第3位に丸めて返す():
    svc = RetrievalService(store=_store(), embed_fn=fake_embed)
    # 「ログイン」「請求」の2語を含む問合せ → T01 との余弦類似度は 1/√2 = 0.7071...
    got = svc.search_tickets("ログインと請求")
    assert got[0]["similarity"] == 0.707


def test_無関係な問合せは該当なし():
    svc = RetrievalService(store=_store(), embed_fn=fake_embed)
    assert svc.search("今日の天気") == {"tickets": [], "articles": []}


def test_保存済みの埋め込みがあれば文書の埋め込みを再計算しない():
    store = _store()
    calls = []

    def counting_embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    svc1 = RetrievalService(store=store, embed_fn=counting_embed)
    svc1.search_tickets("ログイン")
    assert calls == [4, 1]  # 文書4件を1回でまとめて変換 ＋ 問合せ1件
    svc2 = RetrievalService(store=store, embed_fn=counting_embed)
    svc2.search_tickets("ログイン")
    assert calls == [4, 1, 1]  # 2回目は問合せの1件だけ


def test_本文が変わった文書だけ再計算する():
    store = _store()
    calls = []

    def counting_embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    RetrievalService(store=store, embed_fn=counting_embed).search_tickets("x")
    store.docs["ticket"][0]["content"] = "ログインで認証エラー（追記）"
    RetrievalService(store=store, embed_fn=counting_embed).search_tickets("x")
    assert calls == [4, 1, 1, 1]  # 初回: 文書4件＋問合せ1件 / 2回目: 変わった1件＋問合せ1件


def test_埋め込みモデルが変わったら全件を再計算する(monkeypatch):
    """設計メモ 3章 ⑧：モデル名が変わったら、保存済みの埋め込みは使わずに作り直す"""
    store = _store()
    calls = []

    def counting_embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    RetrievalService(store=store, embed_fn=counting_embed).search_tickets("x")
    monkeypatch.setattr(settings, "EMBEDDING_MODEL", "another-model")
    RetrievalService(store=store, embed_fn=counting_embed).search_tickets("x")
    assert calls == [4, 1, 4, 1]


def test_問合せの埋め込みはsearch内で1回だけ():
    """search() は search_tickets と search_articles を両方呼ぶが、同じ問合せ文を
    2回埋め込むのは無駄（I2b）。インスタンス内メモにより問合せ埋め込みは1回だけになる。"""
    calls = []

    def counting_embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    svc = RetrievalService(store=_store(), embed_fn=counting_embed)
    svc.search("ログイン")
    assert calls == [4, 1]  # 文書4件を1回でまとめて変換 ＋ 問合せ1件（tickets/articles共用）


def test_埋め込みが失敗したら空を返して止まらない():
    def broken(texts):
        raise RuntimeError("API down")

    svc = RetrievalService(store=_store(), embed_fn=broken)
    assert svc.search("ログイン") == {"tickets": [], "articles": []}


def test_保存係が失敗しても空を返して止まらない():
    """DB に接続できないときも、検索は例外を上げず空を返す（設計メモ 5章）"""

    class BrokenStore(FakeStore):
        def list_documents(self):
            raise RuntimeError("DB down")

    svc = RetrievalService(store=BrokenStore(), embed_fn=fake_embed)
    assert svc.search("ログイン") == {"tickets": [], "articles": []}
