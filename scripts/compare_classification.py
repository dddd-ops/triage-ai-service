r"""分類の精度比較スクリプト：正解セット30件を OpenAI／Bedrock それぞれで分類し、比較表を作る。

使い方（ai-service フォルダで実行）:
  1) 測る（1回＝1ファイル。結果は ..\04_動作確認\実行ログ\分類比較_<ラベル>_<日時>.json に保存）
     .venv\Scripts\python.exe scripts\compare_classification.py --provider openai
     .venv\Scripts\python.exe scripts\compare_classification.py --provider openai --openai-model gpt-4o-mini
     .venv\Scripts\python.exe scripts\compare_classification.py --provider bedrock
     .venv\Scripts\python.exe scripts\compare_classification.py --provider bedrock --model anthropic.claude-sonnet-5
     .venv\Scripts\python.exe scripts\compare_classification.py --provider anthropic                          （Claude API 直結）
     .venv\Scripts\python.exe scripts\compare_classification.py --provider anthropic --model claude-haiku-4-5
  2) 並べる（json を好きな数だけ渡す。..\03_評価_正解セット\答え合わせ_第3回_OpenAI対Bedrock.md を書き出す）
     .venv\Scripts\python.exe scripts\compare_classification.py --report <openai.json> <bedrock.json>

  --limit 3 を付けると先頭3件だけ流す（設定の確認用・数十円未満）。

何を測るか:
  分類カテゴリの一致率だけ（緊急度・感情は差し替え対象外）。フラグは参考として記録する。
  正解は app/data/past_tickets.json の category 列（正解セット_ラベル付け.xlsx ＋ 拡張20件.xlsx の裁定後分類と
  30件すべて件名・本文・分類が一致することを 2026-09-14 に確認済み）。

費用の出し方:
  Bedrock は応答の usage（実測）。OpenAI は LangChain 経由だと usage が落ちるため、tiktoken で
  入力トークンを数え、出力は返ってきた JSON の長さから見積もる（「推定」と表示）。
  単価は下の PRICE_USD_PER_MTOK（2026-09-14 時点の公表値。変わったらここを直す）。
"""

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GOLD_PATH = ROOT / "app" / "data" / "past_tickets.json"
LOG_DIR = ROOT.parent / "04_動作確認" / "実行ログ"
REPORT_PATH = ROOT.parent / "03_評価_正解セット" / "答え合わせ_第3回_OpenAI対Bedrock.md"

VALID_CATEGORIES = ["tech_trouble", "billing", "account_procedure", "how_to", "feedback", "other"]

# USD / 100万トークン（入力, 出力）。Bedrock のグローバル経路は Anthropic 直販と同額、
# リージョン固定（jp. 等の推論プロファイル）は +10%（platform.claude.com/docs/en/about-claude/pricing）
PRICE_USD_PER_MTOK = {
    "gpt-3.5-turbo": (0.50, 1.50),
    "gpt-3.5-turbo-0125": (0.50, 1.50),
    "gpt-4o-mini": (0.15, 0.60),
    "anthropic.claude-opus-5": (5.00, 25.00),
    "anthropic.claude-opus-4-8": (5.00, 25.00),
    "anthropic.claude-opus-4-7": (5.00, 25.00),
    "anthropic.claude-sonnet-5": (2.00, 10.00),
    "anthropic.claude-haiku-4-5": (1.00, 5.00),
    "anthropic.claude-fable-5-1": (10.00, 50.00),
    "anthropic.claude-fable-5": (10.00, 50.00),
    # Claude API 直結（接頭辞なし）。単価は Bedrock のグローバル経路と同額
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-4-5": (1.00, 5.00),
}
JPY_PER_USD = 150  # 概算用


def load_gold() -> list[dict]:
    rows = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    return [{"id": r["id"], "title": r["title"], "content": r["content"], "gold": r["category"]} for r in rows]


def _openai_token_counter(model: str):
    """tiktoken で数える関数を返す。モデル名が未知なら近い符号化に倒す"""
    try:
        import tiktoken

        try:
            enc = tiktoken.encoding_for_model(model)
        except KeyError:
            enc = tiktoken.get_encoding("o200k_base" if "4o" in model else "cl100k_base")
        return lambda s: len(enc.encode(s))
    except Exception:  # tiktoken が無い環境では文字数/2 の粗い見積もり
        return lambda s: len(s) // 2


async def run(provider: str, model: str | None, limit: int | None, label: str | None) -> Path:
    from app.core.config import settings
    from app.core.logging import configure_logging

    configure_logging("ERROR")
    settings.CLASSIFICATION_PROVIDER = provider
    if provider == "openai" and model:
        settings.OPENAI_MODEL = (
            model  # LangChainService は LLM 生成時にこの値を読む（No.71 で .env と同じ出どころに統一）
        )
    if provider == "bedrock" and model:
        settings.BEDROCK_MODEL_ID = model
    if provider == "anthropic" and model:
        settings.ANTHROPIC_MODEL_ID = model
    used_model = {
        "openai": settings.OPENAI_MODEL,
        "bedrock": settings.BEDROCK_MODEL_ID,
        "anthropic": settings.ANTHROPIC_MODEL_ID,
    }[provider]
    if provider == "anthropic" and not os.getenv("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY が未設定です。.env に ANTHROPIC_API_KEY=（発行したキー）の1行を足してください")

    from app.agents.task_executor_agent import TaskExecutorAgent
    from app.models.agent_schemas import Task
    from app.services.bedrock_service import build_classification_messages
    from app.services.openai_service import OpenAIService

    executor = TaskExecutorAgent(OpenAIService())
    count_tokens = _openai_token_counter(used_model) if provider == "openai" else None

    gold = load_gold()
    if limit:
        gold = gold[:limit]
    print(f"呼び先: {provider} / モデル: {used_model} / 件数: {len(gold)}")
    if provider == "bedrock":
        print(f"リージョン: {settings.BEDROCK_REGION}  （資格情報は環境変数 → ~/.aws の順に解決）")

    cases = []
    for i, g in enumerate(gold, start=1):
        task = Task(
            id=f"cmp-{g['id']}",
            type="classification",
            ticket_id=i,
            ticket_title=g["title"],
            ticket_content=g["content"],
            context=None,
        )
        t0 = time.time()
        res = await executor.execute_task(task)
        sec = round(time.time() - t0, 1)
        out = res.result or {}
        predicted = out.get("category")
        reasoning = out.get("reasoning") or ""
        fell_back = (not res.success) or ("フォールバック" in reasoning) or (predicted not in VALID_CATEGORIES)
        if provider in ("bedrock", "anthropic"):
            tokens_in, tokens_out, tok_kind = None, None, "実測"
            if res.tokens_used is not None:
                # BedrockReply の内訳は executor に残らないため、直近の usage を service から拾う
                svc = executor._bedrock_service
                usage = getattr(svc, "last_usage", None)
                tokens_in = res.tokens_used  # 合計。内訳は下で上書き
                tokens_out = 0
                if usage:
                    tokens_in, tokens_out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        else:
            sys_txt, usr_txt = build_classification_messages(g["title"], g["content"])
            tokens_in = count_tokens(sys_txt) + count_tokens(usr_txt) + 7
            tokens_out = count_tokens(json.dumps(out, ensure_ascii=False))
            tok_kind = "推定"
        case = {
            "id": g["id"],
            "title": g["title"],
            "gold": g["gold"],
            "predicted": predicted,
            "match": (predicted == g["gold"]) and not fell_back,
            "confidence": out.get("confidence"),
            "flags": out.get("flags") or [],
            "reasoning": reasoning,
            "fallback": fell_back,
            "error": res.error or getattr(executor, "last_classification_error", None),
            "seconds": sec,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_kind": tok_kind,
            "model_used": res.model_used,
        }
        cases.append(case)
        mark = "○" if case["match"] else ("！フォールバック" if fell_back else "×")
        if fell_back and case["error"]:
            mark += f"（{case['error'][:120]}）"
        print(
            f"[{i:2d}/{len(gold)}] {g['id']} {g['title'][:22]:<22} 正解={g['gold']:<17} 判定={str(predicted):<17} {mark}  {sec}s"
        )

    n = len(cases)
    matched = sum(c["match"] for c in cases)
    fallbacks = sum(c["fallback"] for c in cases)
    tin = sum(c["tokens_in"] or 0 for c in cases)
    tout = sum(c["tokens_out"] or 0 for c in cases)
    price = PRICE_USD_PER_MTOK.get(used_model)
    cost_usd = round((tin * price[0] + tout * price[1]) / 1_000_000, 4) if price else None
    summary = {
        "provider": provider,
        "model": used_model,
        "n": n,
        "matched": matched,
        "accuracy": round(matched / n, 3) if n else None,
        "fallbacks": fallbacks,
        "avg_seconds": round(sum(c["seconds"] for c in cases) / n, 1) if n else None,
        "tokens_in": tin,
        "tokens_out": tout,
        "tokens_kind": cases[0]["tokens_kind"] if cases else None,
        "cost_usd": cost_usd,
        "cost_jpy": round(cost_usd * JPY_PER_USD, 1) if cost_usd is not None else None,
        "price_usd_per_mtok": price,
        "region": settings.BEDROCK_REGION if provider == "bedrock" else None,
        "started": datetime.now().isoformat(timespec="seconds"),
    }
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    label = label or f"{provider}_{used_model.replace('anthropic.', '').replace('.', '-')}"
    out_path = LOG_DIR / f"分類比較_{label}_{stamp}.json"
    out_path.write_text(
        json.dumps({"summary": summary, "cases": cases}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("-" * 72)
    print(
        f"一致 {matched}/{n}（{summary['accuracy']:.0%}） フォールバック {fallbacks}件  平均 {summary['avg_seconds']}秒/件"
    )
    print(
        f"トークン 入力{tin} 出力{tout}（{summary['tokens_kind']}） 費用 ${cost_usd} ≈ {summary['cost_jpy']}円"
        if cost_usd is not None
        else f"トークン 入力{tin} 出力{tout}（単価未登録のため費用は未計算）"
    )
    print(f"保存: {out_path}")
    return out_path


def _load_runs(paths: list[str]) -> list[dict]:
    runs = []
    for p in paths:
        d = json.loads(Path(p).read_text(encoding="utf-8"))
        d["_path"] = Path(p).name
        runs.append(d)
    return runs


def _run_label(run: dict) -> str:
    s = run["summary"]
    name = {"openai": "OpenAI", "bedrock": "Bedrock", "anthropic": "Claude API"}[s["provider"]]
    return f"{name}：{s['model']}"


def write_report(paths: list[str]) -> Path:
    runs = _load_runs(paths)
    gold = load_gold()
    lines = []
    lines.append("# 答え合わせ 第3回：分類の呼び先を OpenAI と Bedrock（Claude）で比べる")
    lines.append("")
    lines.append(
        f"作成：{datetime.now().strftime('%Y-%m-%d %H:%M')}（`scripts/compare_classification.py --report` が生成。手で直さず再生成する）"
    )
    lines.append("")
    lines.append(
        "対象：正解セット30件（初回10件＋拡張20件・裁定後の分類）。測るのは分類カテゴリの一致率だけ。緊急度・感情・回答案は差し替え対象外。"
    )
    lines.append(
        "プロンプトはどの呼び先も `app/prompts/task_prompts.py` の ClassificationPromptTemplate と同文（Claude 側は末尾に「JSON だけ返す」の1行を追加）。"
    )
    lines.append(
        "「Claude API」は Anthropic の API 直結。Bedrock の新しい窓口と同じ呼び出し形式で、違いは認証（API キー）とモデルIDの接頭辞だけ。"
    )
    lines.append("")
    lines.append("## 1. まとめ")
    lines.append("")
    lines.append(
        "| 呼び先：モデル | 一致 | 一致率 | フォールバック | 平均秒/件 | 入力トークン | 出力トークン | 30件の費用 | 備考 |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for r in runs:
        s = r["summary"]
        cost = f"${s['cost_usd']}（≈{s['cost_jpy']}円）" if s.get("cost_usd") is not None else "未計算"
        note = f"トークンは{s['tokens_kind']}" + (f"・{s['region']}" if s.get("region") else "")
        lines.append(
            f"| {_run_label(r)} | {s['matched']}/{s['n']} | {s['accuracy']:.0%} | {s['fallbacks']} | {s['avg_seconds']} | {s['tokens_in']} | {s['tokens_out']} | {cost} | {note} |"
        )
    if not any(r["summary"]["provider"] == "bedrock" for r in runs):
        lines.append(
            "| Bedrock：（未実行） | — | — | — | — | — | — | — | AWS アカウントの上限が0のため呼べない（2026-11 時点・サポートに申請して不可の回答）。上限が開いたら `--provider bedrock` で埋める |"
        )
    lines.append("")
    lines.append("## 2. カテゴリ別の一致率")
    lines.append("")
    header = "| 正解カテゴリ | 件数 | " + " | ".join(_run_label(r) for r in runs) + " |"
    lines.append(header)
    lines.append("|---|---|" + "---|" * len(runs))
    per_cat = Counter(g["gold"] for g in gold)
    for cat in VALID_CATEGORIES:
        if per_cat[cat] == 0:
            continue
        cells = []
        for r in runs:
            hit = sum(1 for c in r["cases"] if c["gold"] == cat and c["match"])
            tot = sum(1 for c in r["cases"] if c["gold"] == cat)
            cells.append(f"{hit}/{tot}")
        lines.append(f"| {cat} | {per_cat[cat]} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("## 3. 30件の突き合わせ")
    lines.append("")
    lines.append("| No | 問合せ | 正解 | " + " | ".join(_run_label(r) for r in runs) + " |")
    lines.append("|---|---|---|" + "---|" * len(runs))
    by_id = [{c["id"]: c for c in r["cases"]} for r in runs]
    for g in gold:
        cells = []
        for m in by_id:
            c = m.get(g["id"])
            if not c:
                cells.append("—")
            elif c["fallback"]:
                cells.append("！フォールバック")
            else:
                cells.append(("○ " if c["match"] else "× ") + str(c["predicted"]))
        lines.append(f"| {g['id']} | {g['title']} | {g['gold']} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("## 4. 不一致の内訳（モデルの根拠つき）")
    lines.append("")
    for r in runs:
        misses = [c for c in r["cases"] if not c["match"]]
        lines.append(f"### {_run_label(r)}（不一致 {len(misses)} 件）")
        lines.append("")
        if not misses:
            lines.append("なし")
        else:
            lines.append("| No | 問合せ | 正解 | 判定 | 確信度 | フラグ | モデルの根拠 |")
            lines.append("|---|---|---|---|---|---|---|")
            for c in misses:
                reason = (c["reasoning"] or c.get("error") or "").replace("|", "／").replace("\n", " ")
                lines.append(
                    f"| {c['id']} | {c['title']} | {c['gold']} | {c['predicted']} | {c['confidence']} | {', '.join(c['flags']) or 'なし'} | {reason} |"
                )
        lines.append("")
    lines.append("## 5. 読み方の注意")
    lines.append("")
    lines.append("- 一致率は30件での値。1件の差が約3ポイントに相当するため、数ポイントの差は「同程度」と読む。")
    lines.append(
        "- OpenAI 側は temperature 0.0 で固定。Claude 5 系（Opus 5・Sonnet 5）は temperature を受け付けないため、同じ入力でも判定が揺れ得る。差が気になる項目は2回流して確かめる。"
    )
    lines.append(
        "- OpenAI 側は JSON モード（形式の強制）、Claude 側（Bedrock／Claude API）は指示文と本文からの取り出し。取り出しに失敗すればフォールバック（ルールベース）に落ちて「！」で表示される。"
    )
    lines.append(
        "- 費用は単価表 `PRICE_USD_PER_MTOK`（スクリプト冒頭）に基づく。OpenAI のトークンは tiktoken の推定、Claude 側は応答の usage の実測（思考分のトークンも出力に含む）。"
    )
    lines.append("")
    lines.append("根拠ファイル：" + "、".join(f"`04_動作確認/実行ログ/{r['_path']}`" for r in runs))
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"比較表を書き出しました: {REPORT_PATH}")
    return REPORT_PATH


def main():
    p = argparse.ArgumentParser(description="分類の精度比較（OpenAI／Bedrock）")
    p.add_argument("--provider", choices=["openai", "bedrock", "anthropic"], help="測る呼び先")
    p.add_argument(
        "--model", help="Bedrock／Claude API のモデルID（既定は .env の BEDROCK_MODEL_ID／ANTHROPIC_MODEL_ID）"
    )
    p.add_argument("--openai-model", help="OpenAI のモデル名を一時的に上書き（例: gpt-4o-mini）")
    p.add_argument("--limit", type=int, help="先頭N件だけ流す（設定確認用）")
    p.add_argument("--label", help="保存ファイル名のラベル（既定は 呼び先_モデル）")
    p.add_argument("--report", nargs="+", metavar="JSON", help="結果 json を並べて比較表（md）を書き出す")
    a = p.parse_args()
    if a.report:
        write_report(a.report)
        return
    if not a.provider:
        p.error("--provider か --report のどちらかを指定してください")
    model = a.openai_model if a.provider == "openai" else a.model
    asyncio.run(run(a.provider, model, a.limit, a.label))


if __name__ == "__main__":
    main()
