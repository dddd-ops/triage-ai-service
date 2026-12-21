"""検索 SQL の確認（本物の DB を使う。第3期-2・2026-12-17・No.80）。

tests/ の単体テストは保存係をメモリ上の代役に替えているため、SQL 文そのものの誤りは見つけられない。
このフォルダのテストは本物の PostgreSQL（pgvector）に対して、同じ文書・同じベクトルで
「DB の検索結果」と「Python の純粋ロジック（代役）の検索結果」が一致することを確かめる。

実行（リポジトリ直下で。先に docker compose up -d db と scripts\\migrate_json_to_db.py）:
    .venv\\Scripts\\python.exe -m pytest tests_db -q

- 既定の pytest（pytest.ini の testpaths = tests）とコミット前チェックには含めない（DB が要るため）。CI は6段目で実行する
- 埋め込み API は呼ばない。「語が含まれるか」を次元にした偽の埋め込みを、専用のモデル名で DB に入れる
- 終わったら、専用のモデル名の埋め込みを所有者ロールで消す（本物の埋め込みには触れない）
"""

import json
from pathlib import Path

import pytest

from app.core.config import settings
from app.services.db_store import DbStore
from app.services.retrieval_service import RetrievalService
from scripts.migrate_json_to_db import _connect_owner
from tests.fakes import FakeStore

SEED = Path(__file__).resolve().parents[1] / "db" / "seed"
TEST_MODEL = "sql-check-fake-embedding"
VOCAB = [
    "ログイン",
    "パスワード",
    "請求",
    "解約",
    "CSV",
    "エクスポート",
    "電話",
    "プラン",
    "研修",
    "エラー",
    "メール",
    "通知",
    "アカウント",
    "見積",
    "遅い",
    "宛名",
]
QUERIES = [
    "パスワードを忘れてログインできません",
    "請求書の宛名を変更したい",
    "CSV のエクスポートでエラーが出る",
    "解約の手続きとプランの変更について",
    "通知メールが届かない",
    "今日の天気を教えてください",  # どの語も含まない → 該当なし
]


def fake_embed(texts: list[str]) -> list[list[float]]:
    return [[1.0 if w in t else 0.0 for w in VOCAB] for t in texts]


def _load(name: str) -> list[dict]:
    return json.loads((SEED / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def services(monkeypatch_module):
    """本物の DB を使う検索係と、同じ文書を持つ代役の検索係"""
    monkeypatch_module.setattr(settings, "EMBEDDING_MODEL", TEST_MODEL)
    db = RetrievalService(store=DbStore(), embed_fn=fake_embed)
    fake = RetrievalService(
        store=FakeStore(_load("past_tickets.json"), _load("knowledge_articles.json")), embed_fn=fake_embed
    )
    yield db, fake
    conn = _connect_owner()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM embeddings WHERE model = %s", (TEST_MODEL,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


@pytest.mark.parametrize("query", QUERIES)
def test_db_search_equals_pure_python_search(services, query):
    """上位k件の ID・類似度（小数第3位）・文書の項目が、DB と純粋ロジックで同じ"""
    db, fake = services
    got, expected = db.search(query), fake.search(query)
    assert got == expected


def test_search_is_not_empty_for_matching_query(services):
    """上の一致が「両方とも空」で通っていないことの確認（DB に接続できないと検索は空を返すため）"""
    db, _ = services
    assert db.search_tickets("パスワードを忘れてログインできません")
    assert db.search_articles("パスワードを忘れてログインできません")


def test_k_and_threshold_are_applied_in_sql(services):
    db, fake = services
    assert len(db.search_tickets("ログイン", k=1)) == 1
    full_db = db.store.search("ticket", TEST_MODEL, fake_embed(["ログイン パスワード"])[0], 1000, -1.0)
    full_fake = fake.store.search("ticket", TEST_MODEL, fake_embed(["ログイン パスワード"])[0], 1000, -1.0)
    assert len(full_db) == 30  # 下限なしなら全件が返る
    # 偽の埋め込みは同点が多い。同点の並びは DB（ID 昇順）と Python（元の並び）で決め方が違うため、類似度の列で比べる
    assert [round(d["similarity"], 6) for d in full_db] == [round(d["similarity"], 6) for d in full_fake]


def test_changed_text_is_reembedded_once(services):
    """保存済みの埋め込みがあれば作り直さない（本文のハッシュが同じ）"""
    calls = []

    def counting(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    RetrievalService(store=DbStore(), embed_fn=counting).search_tickets("ログイン")
    assert calls == [1]  # 文書47件は保存済み。問合せの1件だけ
