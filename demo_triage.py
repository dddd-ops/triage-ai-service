"""動作確認スクリプト：問合せ文を流して、分類・緊急度・感情・回答案と品質判定を目で見る。

使い方（ai-service フォルダで実行）:
  .venv\\Scripts\\python.exe demo_triage.py                      … 用意した3件を流す
  .venv\\Scripts\\python.exe demo_triage.py "件名" "問合せ本文"    … 自分の文を1件流す
  .venv\\Scripts\\python.exe demo_triage.py --types classification,urgency   … 分析の種類を絞る
  .venv\\Scripts\\python.exe demo_triage.py --verbose             … 内部ログ（INFO）も表示する
  .venv\\Scripts\\python.exe demo_triage.py --search "問合せ本文"   … 検索だけ試す（LLMを呼ばない・数秒）

結果は画面に出すと同時に ..\\04_動作確認\\実行ログ\\ に Markdown で保存する（後から見返す・共有する用）。

なぜ HTTP API（/v1/analysis）を使わないのか:
  routers/analysis.py は問合せ本文を "Sample content" に固定しており、送った文が使われない
  （バックログ No.37、DB接続とセットで直す予定）。そのため司令塔（AgentOrchestrator）を直接呼ぶ。
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.agents.orchestrator import AgentOrchestrator  # noqa: E402
from app.core.logging import configure_logging  # noqa: E402  (import 時点で既定書式が当たる)
from app.services.context_enrichment_service import ContextEnrichmentService  # noqa: E402
from app.services.mcp_gateway_service import MCPGatewayService  # noqa: E402
from app.services.openai_service import OpenAIService  # noqa: E402

# ---- 用意した問合せ（自由に書き換えてよい）-------------------------------------------
DEFAULT_CASES = [
    (
        "ログインできない",
        "今朝からパスワードを入力しても『認証に失敗しました』と表示され、社内の全員がログインできません。"
        "本日15時に顧客向けの報告会があり、システムからレポートを出す必要があります。至急ご対応をお願いします。",
    ),
    (
        "請求金額について",
        "先月分の請求書を確認したところ、契約していないオプションの料金が含まれているようです。"
        "内訳を教えていただけますでしょうか。お手数をおかけしますがよろしくお願いいたします。",
    ),
    (
        "エクスポート機能について",
        "レポートをCSVで出力したいのですが、どのメニューから操作すればよいか分かりません。"
        "マニュアルも探しましたが見つかりませんでした。",
    ),
]
ALL_TYPES = ["classification", "urgency", "sentiment", "response_generation"]
LOG_DIR = Path(__file__).resolve().parent.parent / "04_動作確認" / "実行ログ"

JP = {
    "classification": "分類",
    "urgency": "緊急度",
    "sentiment": "感情",
    "response_generation": "回答案",
    "ok": "ok（そのまま渡せる）",
    "ok_with_notes": "ok_with_notes（注記付きで渡す）",
}


def fmt_result(t: str, r: dict) -> list[str]:
    """分析タイプごとに、見て分かる形の行に整える"""
    out = r.get("result") or {}
    lines: list[str] = []
    if not r.get("success"):
        return [f"  失敗: {r.get('error')}"]
    if t == "classification":
        lines.append(
            f"  カテゴリ: {out.get('category')}  確信度: {out.get('confidence')}  フラグ: {out.get('flags') or 'なし'}"
        )
        lines.append(f"  根拠: {out.get('reasoning')}")
    elif t == "urgency":
        lines.append(f"  レベル: {out.get('level')}  スコア: {out.get('score')}")
        lines.append(f"  判断経路: {' → '.join(out.get('factors') or [])}")
        lines.append(f"  影響の説明: {out.get('business_impact')}")
    elif t == "sentiment":
        lines.append(f"  ラベル: {out.get('label')}  スコア: {out.get('overall_score')}")
        lines.append(f"  困りごと: {out.get('key_concerns')}")
    elif t == "response_generation":
        # 期待トーン＝感情ラベルから規則で決めた値（評価の基準・No.64）。トーン＝モデルの自己申告（参考）
        lines.append(
            f"  期待トーン: {out.get('expected_tone')}  自己申告トーン: {out.get('tone')}  想定解決時間: {out.get('estimated_resolution_time')}"
        )
        srcs = out.get("sources") or []
        if srcs:
            lines.append("  根拠: " + " / ".join(f"[{s['id']}] {s['similarity']:.2f} {s['title']}" for s in srcs))
        else:
            lines.append("  根拠: なし（類似度が閾値未満、または検索が失敗）")
        lines.append(f"  本文: {out.get('response')}")
        for i, s in enumerate(out.get("steps") or [], 1):
            lines.append(f"    手順{i}: {s}")
        for s in out.get("next_actions") or []:
            lines.append(f"    次の行動: {s}")
    else:
        lines.append("  " + json.dumps(out, ensure_ascii=False))
    q = r.get("quality") or {}
    lines.append(f"  品質判定: {JP.get(q.get('verdict'), q.get('verdict'))}  再試行: {r.get('retry_count')}回")
    for n in q.get("notes") or []:
        lines.append(f"    致命の注記: {n}")
    for h in q.get("hints") or []:
        lines.append(f"    軽微の参考: {h}")
    return lines


def search_only(query: str):
    """LLM を呼ばず、検索係の結果だけを見る（何が根拠として拾われるかを安く確かめる）"""
    from app.core.config import settings
    from app.services.retrieval_service import RetrievalService

    svc = RetrievalService()
    res = svc.search(query)
    print(f"問合せ: {query}")
    print(
        f"設定: 上位{settings.RETRIEVAL_TOP_K}件・類似度{settings.RETRIEVAL_MIN_SIMILARITY}以上・{settings.EMBEDDING_MODEL}"
    )
    print("--- 類似チケット")
    for t in res["tickets"] or [{}]:
        if not t:
            print("  該当なし")
            break
        print(f"  [{t['id']}] {t['similarity']:.2f} {t['title']}  → 当時の解決: {t['resolution_summary'][:60]}…")
    print("--- ナレッジ記事")
    for a in res["articles"] or [{}]:
        if not a:
            print("  該当なし")
            break
        print(f"  [{a['id']}] {a['similarity']:.2f} {a['title']}  （更新 {a['updated_at']}）")


async def run(cases, types, verbose):
    configure_logging("INFO" if verbose else "ERROR")
    orch = AgentOrchestrator(
        openai_service=OpenAIService(),
        mcp_gateway=MCPGatewayService(),
        context_enrichment=ContextEnrichmentService(MCPGatewayService()),
    )
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = LOG_DIR / f"{stamp}.md"
    from app.core.config import settings

    # 分類の呼び先（第2期-4）。bedrock なら分類だけ Claude、それ以外の分析は OpenAI のまま
    if settings.CLASSIFICATION_PROVIDER == "bedrock":
        provider_line = f"分類の呼び先: Bedrock {settings.BEDROCK_MODEL_ID}（{settings.BEDROCK_REGION}）／他の分析: OpenAI {settings.OPENAI_MODEL}"
    elif settings.CLASSIFICATION_PROVIDER == "anthropic":
        provider_line = (
            f"分類の呼び先: Claude API {settings.ANTHROPIC_MODEL_ID}／他の分析: OpenAI {settings.OPENAI_MODEL}"
        )
    else:
        provider_line = f"分類の呼び先: OpenAI {settings.OPENAI_MODEL}（他の分析も同じ）"
    md = [f"# 動作確認ログ {stamp}", "", f"分析の種類: {', '.join(types)}", provider_line, ""]

    def emit(line=""):
        print(line)
        md.append(line)

    print(provider_line)

    for i, (title, body) in enumerate(cases, start=1):
        emit("=" * 72)
        emit(f"[{i}] 件名: {title}")
        emit(f"    本文: {body}")
        print("    ... 処理中（1件あたり20〜40秒。外部連携が未設定のため待ち時間を含む）")
        t0 = time.time()
        res = await orch.run_autonomous_analysis(
            ticket_id=i,
            ticket_title=title,
            ticket_content=body,
            user_email="user@example.com",
            analysis_types=types,
            max_retries=3,
        )
        emit(f"    状態: {res['status']}  所要: {time.time() - t0:.1f}秒")
        if res["status"] != "completed":
            emit(f"    エラー: {res.get('error')}")
            continue
        for t in types:
            r = res["results"].get(t, {})
            emit(f"--- {JP[t]} ({t})")
            for line in fmt_result(t, r):
                emit(line)
        md.append("")
        md.append("<details><summary>生の出力（JSON）</summary>")
        md.append("")
        md.append("```json")
        md.append(json.dumps(res["results"], ensure_ascii=False, indent=2))
        md.append("```")
        md.append("</details>")
        md.append("")
    emit("=" * 72)
    log_path.write_text("\n".join(md), encoding="utf-8")
    print(f"ログを保存しました: {log_path}")


def main():
    p = argparse.ArgumentParser(description="トリアージAI 動作確認")
    p.add_argument("title", nargs="?", help="件名")
    p.add_argument("body", nargs="?", help="問合せ本文")
    p.add_argument("--types", default=",".join(ALL_TYPES), help="カンマ区切り: " + ",".join(ALL_TYPES))
    p.add_argument("--verbose", action="store_true", help="内部ログ（INFO）も表示")
    p.add_argument("--search", metavar="問合せ文", help="検索だけ試す（LLMを呼ばない）")
    a = p.parse_args()
    if a.search:
        configure_logging("INFO" if a.verbose else "ERROR")
        search_only(a.search)
        return
    types = [t.strip() for t in a.types.split(",") if t.strip()]
    bad = [t for t in types if t not in ALL_TYPES]
    if bad:
        sys.exit(f"未対応の分析タイプ: {bad}  使えるのは {ALL_TYPES}")
    if a.title and not a.body:
        sys.exit('件名と本文の2つを指定してください（例: demo_triage.py "件名" "本文"）')
    cases = [(a.title, a.body)] if a.title else DEFAULT_CASES
    asyncio.run(run(cases, types, a.verbose))


if __name__ == "__main__":
    main()
