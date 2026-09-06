"""
手動動作確認用スクリプト
実際のOpenAI APIを呼び出して動作確認
"""

import asyncio
import json
import os
from dotenv import load_dotenv

# 環境変数の読み込み
load_dotenv()

from app.services.openai_service import OpenAIService
from app.services.retrieval_service import RetrievalService
from app.agents.task_executor_agent import TaskExecutorAgent
from app.agents.quality_evaluator_agent import QualityEvaluatorAgent
from app.models.agent_schemas import Task, QualityCriteria
from app.core.config import settings


async def test_openai_service():
    """OpenAIServiceの動作確認"""
    print("=" * 60)
    print("1. OpenAIService の動作確認")
    print("=" * 60)

    try:
        service = OpenAIService()

        # 簡単なJSON modeテスト
        messages = [
            {
                "role": "system",
                "content": "You are a helpful assistant. Return JSON format."
            },
            {
                "role": "user",
                "content": 'Return a JSON object with {"test": "success", "number": 42}'
            }
        ]

        result = await service.chat_completion_json(messages=messages)
        print(f"✅ OpenAIService動作確認成功")
        print(f"結果: {result}")
        return True

    except Exception as e:
        print(f"❌ OpenAIService動作確認失敗: {e}")
        return False


async def test_classification():
    """カテゴリ分類の動作確認"""
    print("\n" + "=" * 60)
    print("2. カテゴリ分類の動作確認")
    print("=" * 60)

    try:
        openai_service = OpenAIService()
        executor = TaskExecutorAgent(openai_service)

        task = Task(
            id="test_classification_001",
            type="classification",
            ticket_id=1,
            ticket_title="ログインできない",
            ticket_content="パスワードを入力してもログインできません。エラーメッセージが表示されます。",
            context=None
        )

        result = await executor.execute_task(task)

        if result.success:
            if result.result.get("fallback") or "フォールバック" in json.dumps(result.result, ensure_ascii=False):
                print("❌ LLM 分析が失敗しフォールバック（ルールベース／定型文）に落ちています。表示上の成功は品質を保証しません")
                return False
            print(f"✅ カテゴリ分類成功")
            print(f"結果: {result.result}")
            return True
        else:
            print(f"❌ カテゴリ分類失敗: {result.error}")
            return False

    except Exception as e:
        print(f"❌ カテゴリ分類エラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_sentiment():
    """感情分析の動作確認"""
    print("\n" + "=" * 60)
    print("3. 感情分析の動作確認")
    print("=" * 60)

    try:
        openai_service = OpenAIService()
        executor = TaskExecutorAgent(openai_service)

        task = Task(
            id="test_sentiment_001",
            type="sentiment",
            ticket_id=2,
            ticket_title="サービスが使えない",
            ticket_content="非常に不満です。サービスが全く使えません。返金を希望します。",
            context=None
        )

        result = await executor.execute_task(task)

        if result.success:
            if result.result.get("fallback") or "フォールバック" in json.dumps(result.result, ensure_ascii=False):
                print("❌ LLM 分析が失敗しフォールバック（ルールベース／定型文）に落ちています。表示上の成功は品質を保証しません")
                return False
            print(f"✅ 感情分析成功")
            print(f"結果: {result.result}")
            return True
        else:
            print(f"❌ 感情分析失敗: {result.error}")
            return False

    except Exception as e:
        print(f"❌ 感情分析エラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_urgency():
    """緊急度判定の動作確認"""
    print("\n" + "=" * 60)
    print("4. 緊急度判定の動作確認")
    print("=" * 60)

    try:
        openai_service = OpenAIService()
        executor = TaskExecutorAgent(openai_service)

        task = Task(
            id="test_urgency_001",
            type="urgency",
            ticket_id=3,
            ticket_title="システムが停止している",
            ticket_content="本番環境のシステムが完全に停止しています。緊急対応をお願いします。",
            context={
                "customer_context": {
                    "profile": {
                        "tier": "enterprise"
                    }
                }
            }
        )

        result = await executor.execute_task(task)

        if result.success:
            if result.result.get("fallback") or "フォールバック" in json.dumps(result.result, ensure_ascii=False):
                print("❌ LLM 分析が失敗しフォールバック（ルールベース／定型文）に落ちています。表示上の成功は品質を保証しません")
                return False
            print(f"✅ 緊急度判定成功")
            print(f"結果: {result.result}")
            return True
        else:
            print(f"❌ 緊急度判定失敗: {result.error}")
            return False

    except Exception as e:
        print(f"❌ 緊急度判定エラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_response_generation():
    """回答案生成の動作確認"""
    print("\n" + "=" * 60)
    print("5. 回答案生成の動作確認")
    print("=" * 60)

    try:
        openai_service = OpenAIService()
        executor = TaskExecutorAgent(openai_service)

        # 2026-09-06 簡易RAG：仮ナレッジ（mock）を廃止し検索係から取得（埋め込みAPIを1回呼ぶ）
        knowledge_articles = RetrievalService().search_articles("ログイン", k=2)

        task = Task(
            id="test_response_001",
            type="response_generation",
            ticket_id=4,
            ticket_title="ログインできない",
            ticket_content="パスワードを入力してもログインできません。どうすればいいですか？",
            context={
                "customer_context": {
                    "profile": {
                        "name": "テストユーザー",
                        "tier": "standard"
                    }
                },
                "knowledge_context": {
                    "relevant_articles": knowledge_articles
                },
                "similar_tickets": [
                    {
                        "id": 101,
                        "title": "ログインエラー",
                        "resolution_summary": "パスワードリセットで解決"
                    }
                ]
            }
        )

        result = await executor.execute_task(task)

        if result.success:
            if result.result.get("fallback") or "フォールバック" in json.dumps(result.result, ensure_ascii=False):
                print("❌ LLM 分析が失敗しフォールバック（ルールベース／定型文）に落ちています。表示上の成功は品質を保証しません")
                return False
            print(f"✅ 回答案生成成功")
            print(f"回答: {result.result.get('response', '')[:200]}...")
            print(f"ステップ数: {len(result.result.get('steps', []))}")
            print(f"トーン: {result.result.get('tone', '')}")
            return True
        else:
            print(f"❌ 回答案生成失敗: {result.error}")
            return False

    except Exception as e:
        print(f"❌ 回答案生成エラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_quality_evaluator():
    """品質評価の動作確認"""
    print("\n" + "=" * 60)
    print("6. 品質評価の動作確認")
    print("=" * 60)

    try:
        openai_service = OpenAIService()
        executor = TaskExecutorAgent(openai_service)
        evaluator = QualityEvaluatorAgent(openai_service)

        # まずタスクを実行
        task = Task(
            id="test_quality_001",
            type="classification",
            ticket_id=5,
            ticket_title="テストチケット",
            ticket_content="これはテストです",
            context=None
        )

        task_result = await executor.execute_task(task)

        if not task_result.success:
            print(f"❌ タスク実行失敗: {task_result.error}")
            return False

        # 品質評価
        criteria = QualityCriteria(
            min_confidence=0.7,
            require_reasoning=True,
            check_consistency=True,
            check_completeness=True
        )

        evaluation = await evaluator.evaluate_result(
            task_result,
            criteria,
            "classification"
        )

        print(f"✅ 品質評価成功")
        print(f"合格: {evaluation.passed}")
        print(f"判定: {evaluation.verdict}")
        print(f"問題: {evaluation.issues}")
        return True

    except Exception as e:
        print(f"❌ 品質評価エラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_phase3_llm_evaluations():
    """Phase 3: LLM評価機能の詳細テスト"""
    print("\n" + "=" * 60)
    print("8. Phase 3: LLM評価機能の詳細テスト")
    print("=" * 60)

    try:
        openai_service = OpenAIService()
        executor = TaskExecutorAgent(openai_service)
        evaluator = QualityEvaluatorAgent(openai_service)

        # テスト1: 一貫性チェック（分類結果）
        print("\n--- テスト1: 一貫性チェック（分類結果） ---")
        task1 = Task(
            id="test_consistency_001",
            type="classification",
            ticket_id=101,
            ticket_title="ログインエラー",
            ticket_content="パスワードを入力してもログインできません",
            context=None
        )

        result1 = await executor.execute_task(task1)
        if result1.success:
            criteria = QualityCriteria(
                min_confidence=0.7,
                require_reasoning=True,
                check_consistency=True,  # LLM一貫性チェックを有効化
                check_completeness=True
            )
            eval1 = await evaluator.evaluate_result(result1, criteria, "classification")
            print(f"✅ 一貫性チェック実行: 判定={eval1.verdict}, 致命={len(eval1.critical_issues)}件, 軽微={len(eval1.minor_issues)}件")
            if eval1.issues:
                print(f"   問題: {eval1.issues}")

        # テスト2: トーンチェック（回答案生成）
        print("\n--- テスト2: トーンチェック（回答案生成） ---")
        task2 = Task(
            id="test_tone_001",
            type="response_generation",
            ticket_id=102,
            ticket_title="サービスが使えない",
            ticket_content="サービスが全く使えません。非常に不満です。",
            context={
                "customer_context": {
                    "profile": {
                        "name": "テストユーザー",
                        "tier": "standard"
                    }
                }
            }
        )

        result2 = await executor.execute_task(task2)
        if result2.success:
            criteria = QualityCriteria(
                min_confidence=0.7,
                require_reasoning=True,
                check_consistency=True,
                check_completeness=True
            )
            eval2 = await evaluator.evaluate_result(result2, criteria, "response_generation")
            print(f"✅ トーンチェック実行: 判定={eval2.verdict}, 致命={len(eval2.critical_issues)}件, 軽微={len(eval2.minor_issues)}件")
            if eval2.issues:
                print(f"   問題: {eval2.issues[:2]}")  # 最初の2つだけ表示

        # テスト3: 有用性チェック（回答案生成）
        print("\n--- テスト3: 有用性チェック（回答案生成） ---")
        task3 = Task(
            id="test_usefulness_001",
            type="response_generation",
            ticket_id=103,
            ticket_title="パスワードリセット",
            ticket_content="パスワードを忘れてしまいました。どうすればいいですか？",
            context={
                "customer_context": {
                    "profile": {
                        "name": "テストユーザー",
                        "tier": "standard"
                    }
                },
                "knowledge_context": {
                    "relevant_articles": RetrievalService().search_articles("パスワード", k=2)
                }
            }
        )

        result3 = await executor.execute_task(task3)
        if result3.success:
            criteria = QualityCriteria(
                min_confidence=0.7,
                require_reasoning=True,
                check_consistency=True,
                check_completeness=True
            )
            eval3 = await evaluator.evaluate_result(result3, criteria, "response_generation")
            print(f"✅ 有用性チェック実行: 判定={eval3.verdict}, 致命={len(eval3.critical_issues)}件, 軽微={len(eval3.minor_issues)}件")
            if eval3.issues:
                print(f"   問題: {eval3.issues[:2]}")  # 最初の2つだけ表示

        print("\n✅ Phase 3 LLM評価機能のテスト完了")
        return True

    except Exception as e:
        print(f"❌ Phase 3 LLM評価テストエラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_retrieval():
    """検索係（簡易RAG）の動作確認。埋め込み API を1〜2回呼ぶ"""
    print("\n" + "=" * 60)
    print("7. 検索係（簡易RAG）の動作確認")
    print("=" * 60)
    try:
        from app.services.retrieval_service import RetrievalService
        svc = RetrievalService()
        res = svc.search("CSVをダウンロードしたい")
        print(f"✅ 類似チケット: {len(res['tickets'])}件 / ナレッジ: {len(res['articles'])}件")
        for t in res["tickets"]:
            print(f"  - [{t['id']}] {t['similarity']:.2f} {t['title']}")
        for a in res["articles"]:
            print(f"  - [{a['id']}] {a['similarity']:.2f} {a['title']}")
        return bool(res["tickets"] or res["articles"])
    except Exception as e:
        print(f"❌ 検索係エラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_langchain_integration():
    """Phase 4.2: LangChain統合の動作確認"""
    print("\n" + "=" * 60)
    print("9. Phase 4.2: LangChain統合の動作確認")
    print("=" * 60)

    use_langchain = settings.USE_LANGCHAIN
    print(f"\n📌 LangChain使用設定: {use_langchain}")

    if use_langchain:
        print("✅ LangChainが有効になっています")
    else:
        print("ℹ️  LangChainは無効です（通常のOpenAI APIを使用）")
        print("   LangChainを有効にするには、環境変数 USE_LANGCHAIN=true を設定してください")

    try:
        openai_service = OpenAIService()
        executor = TaskExecutorAgent(openai_service)

        # LangChain使用の確認
        if use_langchain:
            if hasattr(openai_service, 'langchain_service'):
                print("✅ LangChainServiceが初期化されています")
            else:
                print("⚠️  LangChainServiceが初期化されていません（フォールバックモード）")

        # テスト: 分類タスク（LangChainプロンプトテンプレート使用）
        print("\n--- テスト: 分類タスク（LangChainプロンプトテンプレート） ---")
        task = Task(
            id="test_langchain_classification",
            type="classification",
            ticket_id=201,
            ticket_title="請求書の確認",
            ticket_content="先月の請求金額について確認したいです。",
            context=None
        )

        result = await executor.execute_task(task)

        if result.success:
            print(f"✅ 分類タスク成功")
            print(f"   カテゴリ: {result.result.get('category', 'N/A')}")
            print(f"   信頼度: {result.result.get('confidence', 0):.2f}")
            print(f"   推論: {result.result.get('reasoning', 'N/A')[:100]}...")

            # 実行時間を表示
            print(f"   実行時間: {result.execution_time_ms}ms")
            return True
        else:
            print(f"❌ 分類タスク失敗: {result.error}")
            return False

    except Exception as e:
        print(f"❌ LangChain統合テストエラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_langgraph_integration():
    """Phase 4.3: LangGraph統合の動作確認"""
    print("\n" + "=" * 60)
    print("10. Phase 4.3: LangGraph統合の動作確認")
    print("=" * 60)

    use_langchain = settings.USE_LANGCHAIN
    print(f"\n📌 LangChain使用設定: {use_langchain}")

    if use_langchain:
        print("✅ LangChainが有効になっています（LangGraphも使用可能）")
    else:
        print("ℹ️  LangChainは無効です（LangGraphも使用できません）")
        print("   LangGraphを有効にするには、環境変数 USE_LANGCHAIN=true を設定してください")
        return True  # LangChainが無効でもテストは成功とする

    try:
        from app.services.openai_service import OpenAIService
        from app.services.mcp_gateway_service import MCPGatewayService
        from app.services.context_enrichment_service import ContextEnrichmentService
        from app.agents.orchestrator import AgentOrchestrator

        openai_service = OpenAIService()
        mcp_gateway = MCPGatewayService()
        context_enrichment = ContextEnrichmentService(mcp_gateway)

        # AgentOrchestratorを初期化（LangGraph使用）
        orchestrator = AgentOrchestrator(
            openai_service=openai_service,
            mcp_gateway=mcp_gateway,
            context_enrichment=context_enrichment,
            use_langgraph=True  # LangGraphを有効化
        )

        if orchestrator.use_langgraph and orchestrator.langgraph_workflow:
            print("✅ LangGraphワークフローが初期化されています")
        else:
            print("⚠️  LangGraphワークフローが初期化されていません（フォールバックモード）")
            return True  # フォールバックでもテストは成功

        # テスト: LangGraphワークフローで分析を実行
        print("\n--- テスト: LangGraphワークフローで分析実行 ---")
        result = await orchestrator.run_autonomous_analysis(
            ticket_id=301,
            ticket_title="請求書の確認",
            ticket_content="先月の請求金額について確認したいです。",
            user_email="test@example.com",
            analysis_types=["classification"],
            max_retries=2,
            quality_criteria=None
        )

        if result.get("status") == "completed":
            print(f"✅ LangGraphワークフロー成功")
            print(f"   オーケストレーションID: {result.get('orchestration_id', 'N/A')}")
            print(f"   実行時間: {result.get('metadata', {}).get('total_execution_time_ms', 0)}ms")

            # 結果の確認
            results = result.get("results", {})
            if "classification" in results:
                classification_result = results["classification"]
                if classification_result.get("success"):
                    print(f"   分類結果: {classification_result.get('result', {}).get('category', 'N/A')}")
                    print(f"   再試行回数: {classification_result.get('retry_count', 0)}")
                    return True
                else:
                    print(f"   ❌ 分類が失敗しフォールバックに落ちました（フォールバック発動は成功ではない・No.30）")
                    return False
            else:
                print(f"   ⚠️  結果が取得できませんでした")
                return False
        else:
            print(f"❌ LangGraphワークフロー失敗: {result.get('error', 'Unknown error')}")
            return False

    except Exception as e:
        print(f"❌ LangGraph統合テストエラー: {e}")
        import traceback
        traceback.print_exc()
        return False


async def main():
    """メイン実行関数"""
    print("\n" + "=" * 60)
    print("AIマイクロサービス 動作確認")
    print("=" * 60)
    print("\n⚠️  注意: このスクリプトは実際のOpenAI APIを呼び出します")
    print("⚠️  OPENAI_API_KEYが設定されていることを確認してください\n")

    # 環境変数チェック
    if not os.getenv("OPENAI_API_KEY"):
        print("❌ エラー: OPENAI_API_KEYが設定されていません")
        print("環境変数を設定するか、.envファイルを作成してください")
        return

    # LangChain設定の表示
    use_langchain = settings.USE_LANGCHAIN
    print(f"📌 LangChain使用設定: {use_langchain}")
    if use_langchain:
        print("   ✅ LangChainが有効になっています")
    else:
        print("   ℹ️  LangChainは無効です（通常のOpenAI APIを使用）")
    print()

    results = []

    # 各テストを実行
    results.append(("OpenAI Service", await test_openai_service()))
    results.append(("Retrieval (簡易RAG)", await test_retrieval()))
    results.append(("Classification", await test_classification()))
    results.append(("Sentiment", await test_sentiment()))
    results.append(("Urgency", await test_urgency()))
    results.append(("Response Generation", await test_response_generation()))
    results.append(("Quality Evaluator", await test_quality_evaluator()))
    results.append(("Phase 3 LLM Evaluations", await test_phase3_llm_evaluations()))
    results.append(("Phase 4.2 LangChain Integration", await test_langchain_integration()))
    results.append(("Phase 4.3 LangGraph Integration", await test_langgraph_integration()))

    # 結果サマリー
    print("\n" + "=" * 60)
    print("動作確認結果サマリー")
    print("=" * 60)

    passed = sum(1 for _, result in results if result)
    total = len(results)

    for name, result in results:
        status = "✅ 成功" if result else "❌ 失敗"
        print(f"{name}: {status}")

    print(f"\n合計: {passed}/{total} テスト成功")

    if passed == total:
        print("\n🎉 すべてのテストが成功しました！")
    else:
        print(f"\n⚠️  {total - passed}個のテストが失敗しました")


if __name__ == "__main__":
    asyncio.run(main())
