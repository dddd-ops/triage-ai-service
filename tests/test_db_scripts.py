"""データ層のスクリプトと保存係の、DB を使わない部分の単体テスト（第3期-2・2026-12-16・No.80）。

- スキーマ変更ファイルの並びと「未適用だけを選ぶ」判定（設計メモ 3章 ⑦）
- JSON の1件を SQL のパラメータに並べる変換
- 埋め込みキャッシュのうち、本文のハッシュとモデル名が今の文書と合うものだけを DB へ移す判定（⑧）
- 回帰の突き合わせ（上位k件の ID と類似度、全順位）
- ベクトルの文字列表現と、DB エラーコードの取り出し
"""

from app.services.db_store import sqlstate_of, vector_literal
from app.services.retrieval_service import _doc_text, _hash
from scripts.migrate_json_to_db import (
    article_params,
    embedding_rows,
    migration_versions,
    pending_migrations,
    ticket_params,
)
from scripts.verify_search_regression import compare_query

TICKET = {
    "id": "T01",
    "title": "ログインできない",
    "content": "認証エラー",
    "category": "tech_trouble",
    "urgency": "high",
    "customer_tier": "standard",
    "resolution_summary": "再設定で解決",
    "resolution_time_hours": 1.0,
    "resolved_at": "2026-07-01",
}
ARTICLE = {
    "id": "KB-001",
    "title": "ログインできない場合",
    "category": "tech_trouble",
    "content": "手順",
    "tags": ["login", "認証"],
    "updated_at": "2026-06-01",
}


def test_vector_literal_is_pgvector_text_form():
    assert vector_literal([1, 0.5, -0.25]) == "[1.0,0.5,-0.25]"


def test_sqlstate_is_read_from_driver_error():
    assert sqlstate_of(Exception({"S": "ERROR", "C": "23503", "M": "violates foreign key"})) == "23503"
    assert sqlstate_of(Exception("connection refused")) == ""
    assert sqlstate_of(Exception()) == ""


def test_migration_versions_are_sorted_and_skip_down_files(tmp_path):
    for name in ("002_add.sql", "001_init.sql", "001_init.down.sql", "002_add.down.sql", "memo.txt"):
        (tmp_path / name).write_text("-- x", encoding="utf-8")
    assert migration_versions(tmp_path) == ["001_init", "002_add"]


def test_pending_migrations_are_the_unapplied_ones_in_order():
    assert pending_migrations(["001_init", "002_add", "003_more"], {"001_init"}) == ["002_add", "003_more"]
    assert pending_migrations(["001_init"], {"001_init"}) == []


def test_ticket_and_article_params_follow_column_order():
    assert ticket_params(TICKET) == (
        "T01",
        "ログインできない",
        "認証エラー",
        "tech_trouble",
        "high",
        "standard",
        "再設定で解決",
        1.0,
        "2026-07-01",
    )
    # tags は JSON の文字列にして渡す（SQL 側で ::jsonb）
    assert article_params(ARTICLE) == (
        "KB-001",
        "ログインできない場合",
        "tech_trouble",
        "手順",
        '["login", "認証"]',
        "2026-06-01",
    )


def test_embedding_rows_take_only_cache_entries_matching_current_text_and_model():
    changed = dict(ARTICLE, id="KB-002", content="本文が変わった")
    cache = {
        "model": "m1",
        "items": {
            "T01": {"hash": _hash(_doc_text(TICKET)), "vector": [1.0, 0.0]},
            "KB-001": {"hash": _hash(_doc_text(ARTICLE)), "vector": [0.0, 1.0]},
            "KB-002": {"hash": "0" * 40, "vector": [0.5, 0.5]},  # 古い本文のハッシュ → 移さない
        },
    }
    rows = embedding_rows([TICKET], [ARTICLE, changed], cache, "m1")
    assert rows == [
        ("ticket", "T01", _hash(_doc_text(TICKET)), [1.0, 0.0]),
        ("article", "KB-001", _hash(_doc_text(ARTICLE)), [0.0, 1.0]),
    ]
    # モデル名が違うキャッシュは1件も移さない（アプリが初回の検索で作り直す）
    assert embedding_rows([TICKET], [ARTICLE], cache, "m2") == []
    assert embedding_rows([TICKET], [ARTICLE], None, "m1") == []


def _baseline():
    return {
        "query_id": "T01",
        "tickets": [{"id": "T01", "similarity": 1.0}, {"id": "T06", "similarity": 0.501}],
        "tickets_full": [["T01", 1.0], ["T06", 0.501234], ["T10", 0.3]],
        "articles": [{"id": "KB-001", "similarity": 0.724}],
        "articles_full": [["KB-001", 0.724111], ["KB-003", 0.2]],
    }


def test_compare_query_matches_when_ids_and_similarities_agree():
    after = {
        "tickets": [{"id": "T01", "similarity": 1.0}, {"id": "T06", "similarity": 0.501}],
        "tickets_full": [["T01", 0.9999999], ["T06", 0.5012341], ["T10", 0.3000001]],
        "articles": [{"id": "KB-001", "similarity": 0.724}],
        "articles_full": [["KB-001", 0.7241111], ["KB-003", 0.2]],
    }
    got = compare_query(_baseline(), after)
    assert got["top_ids_match"] is True
    assert got["top_similarity_match"] is True
    assert got["full_order_match"] is True
    assert got["max_abs_diff"] < 1e-6


def test_compare_query_reports_differences():
    after = {
        "tickets": [{"id": "T01", "similarity": 1.0}, {"id": "T10", "similarity": 0.502}],
        "tickets_full": [["T01", 1.0], ["T10", 0.502], ["T06", 0.501234]],
        "articles": [{"id": "KB-001", "similarity": 0.725}],
        "articles_full": [["KB-001", 0.725], ["KB-003", 0.2]],
    }
    got = compare_query(_baseline(), after)
    assert got["top_ids_match"] is False
    assert got["top_similarity_match"] is False
    assert got["full_order_match"] is False
    assert got["max_abs_diff"] > 0.2  # T10: 0.3 → 0.502
    assert any("tickets" in d for d in got["details"])
