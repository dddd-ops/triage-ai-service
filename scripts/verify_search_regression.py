"""検索の回帰確認（第3期-2・2026-12-16・No.80）。改修前（JSON＋Python 計算）と改修後（DB＋pgvector）を突き合わせる。

使い方（リポジトリ直下で。先に docker compose up -d db と scripts\\migrate_json_to_db.py）:
    .venv\\Scripts\\python.exe scripts\\verify_search_regression.py
    .venv\\Scripts\\python.exe scripts\\verify_search_regression.py --explain     （検索 SQL の実行計画も出す）

問合せは検索対象チケット30件の「件名＋本文」。問合せベクトルは db/seed/embeddings_cache.json にある
同じ文書のベクトルを使う（改修前の基準値と同じ入力。埋め込み API も LLM も呼ばない）。
差が出た場合、それは DB 側の計算（pgvector は単精度で持つ）によるものと切り分けられる。

見るもの:
  1. 上位k件（下限つき。アプリが実際に返すもの）の ID の並びが同じか
  2. その類似度（小数第3位）が同じか
  3. 下限なしの全順位の並びが同じか、類似度の差の最大はいくつか
結果は ..\\04_動作確認\\実行ログ に md で保存する。1件でも 1 か 2 が違えば終了コード 1。
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import settings  # noqa: E402

LOG_DIR = ROOT.parent / "04_動作確認" / "実行ログ"
DEFAULT_BASELINE = LOG_DIR / "検索基準_改修前_20261216.json"
KINDS = (("tickets", "ticket"), ("articles", "article"))


def compare_query(before: dict, after: dict) -> dict:
    """問合せ1件ぶんの突き合わせ。before は基準値の1行、after は同じ形（tickets・tickets_full・articles・articles_full）"""
    top_ids = top_sim = full_order = True
    max_diff = 0.0
    details: list[str] = []
    for key, _ in KINDS:
        b_top, a_top = before[key], after[key]
        if [x["id"] for x in b_top] != [x["id"] for x in a_top]:
            top_ids = False
            details.append(f"{key} 上位: {[x['id'] for x in b_top]} → {[x['id'] for x in a_top]}")
        elif [x["similarity"] for x in b_top] != [x["similarity"] for x in a_top]:
            top_sim = False
            details.append(f"{key} 類似度: {[x['similarity'] for x in b_top]} → {[x['similarity'] for x in a_top]}")
        if [x["id"] for x in b_top] != [x["id"] for x in a_top]:
            top_sim = False
        b_full, a_full = before[key + "_full"], after[key + "_full"]
        if [i for i, _ in b_full] != [i for i, _ in a_full]:
            full_order = False
            details.append(f"{key} 全順位の並びが違う")
        a_by_id = dict(a_full)
        for doc_id, sim in b_full:
            if doc_id in a_by_id:
                max_diff = max(max_diff, abs(sim - a_by_id[doc_id]))
            else:
                details.append(f"{key} 全順位に {doc_id} が無い")
                full_order = False
    return {
        "query_id": before["query_id"],
        "top_ids_match": top_ids,
        "top_similarity_match": top_sim,
        "full_order_match": full_order,
        "max_abs_diff": max_diff,
        "details": details,
    }


def _search_after(store, vectors: dict, query_id: str, model: str, top_k: int, min_similarity: float) -> dict:
    qvec = vectors[query_id]
    row: dict = {}
    for key, kind in KINDS:
        top = store.search(kind, model, qvec, top_k, min_similarity)
        row[key] = [{"id": d["id"], "similarity": round(d["similarity"], 3)} for d in top]
        full = store.search(kind, model, qvec, 100000, -1.0)
        row[key + "_full"] = [[d["id"], round(d["similarity"], 6)] for d in full]
    return row


def _report(baseline: dict, results: list[dict], explain: list[str] | None) -> str:
    n = len(results)
    ok_ids = sum(r["top_ids_match"] for r in results)
    ok_sim = sum(r["top_similarity_match"] for r in results)
    ok_full = sum(r["full_order_match"] for r in results)
    worst = max(r["max_abs_diff"] for r in results)
    lines = [
        "# 検索の回帰確認（改修前 JSON＋Python 計算 対 改修後 DB＋pgvector）",
        "",
        f"実行：{datetime.now().strftime('%Y-%m-%d %H:%M')}　埋め込みモデル：{baseline['embedding_model']}　"
        f"上位k件：{baseline['top_k']}　類似度の下限：{baseline['min_similarity']}",
        "",
        "| 確認 | 一致 |",
        "|---|---|",
        f"| 上位k件の ID の並び（チケット・記事とも） | {ok_ids}/{n} |",
        f"| 上位k件の類似度（小数第3位） | {ok_sim}/{n} |",
        f"| 下限なしの全順位の並び | {ok_full}/{n} |",
        f"| 類似度の差の最大（小数第6位で比較） | {worst:.6f} |",
        "",
        "| 問合せ | 上位ID | 類似度 | 全順位 | 差の最大 | 違いの内容 |",
        "|---|---|---|---|---|---|",
    ]
    mark = {True: "一致", False: "不一致"}
    for r in results:
        lines.append(
            f"| {r['query_id']} | {mark[r['top_ids_match']]} | {mark[r['top_similarity_match']]} | "
            f"{mark[r['full_order_match']]} | {r['max_abs_diff']:.6f} | {'／'.join(r['details']) or '—'} |"
        )
    if explain:
        # 実行計画には問合せベクトル（1536個の数値）がそのまま出るため、長い行は先頭だけ残す
        short = [x if len(x) <= 200 else x[:200] + " …（以下ベクトルの数値。省略）" for x in explain]
        lines += ["", "## 検索 SQL の実行計画（チケット・EXPLAIN ANALYZE）", "", "```", *short, "```"]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="検索の回帰確認（改修前の基準値と DB の検索結果の突き合わせ）")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE, help="改修前の基準値（json）")
    parser.add_argument("--explain", action="store_true", help="検索 SQL の実行計画を取ってレポートに付ける")
    args = parser.parse_args()

    from app.services.db_store import DbStore

    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    cache = json.loads((ROOT / "db" / "seed" / "embeddings_cache.json").read_text(encoding="utf-8"))
    model = baseline["embedding_model"]
    if cache.get("model") != model or settings.EMBEDDING_MODEL != model:
        raise SystemExit("基準値・キャッシュ・設定の埋め込みモデル名が一致しません")
    vectors = {doc_id: item["vector"] for doc_id, item in cache["items"].items()}

    store = DbStore()
    results = []
    for before in baseline["queries"]:
        after = _search_after(store, vectors, before["query_id"], model, baseline["top_k"], baseline["min_similarity"])
        results.append(compare_query(before, after))

    explain = None
    if args.explain:
        first = baseline["queries"][0]["query_id"]
        explain = store.explain_search("ticket", model, vectors[first], baseline["top_k"], baseline["min_similarity"])

    report = _report(baseline, results, explain)
    out = LOG_DIR / f"検索回帰_改修後_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
    out.write_text(report, encoding="utf-8")
    print(report)
    print(f"保存先: {out}")
    if not all(r["top_ids_match"] and r["top_similarity_match"] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
