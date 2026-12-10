"""ルールベースのフォールバック分類（LLM 失敗時）が返すカテゴリ名の検証（No.74）。
2026-09-01 の6区分再設計の反映漏れで、旧名（technical_issue・billing_question・feature_request）を
返していた。新6区分に写像され、valid_categories に必ず含まれることを確かめる。"""

import pytest

from app.agents.task_executor_agent import TaskExecutorAgent
from app.core.quality_config import QUALITY_THRESHOLDS
from app.models.agent_schemas import Task

VALID = QUALITY_THRESHOLDS["classification"]["valid_categories"]


def _task(title, content):
    return Task(id="t", type="classification", ticket_id=1, ticket_title=title, ticket_content=content, context=None)


def _fallback(title, content):
    return TaskExecutorAgent(openai_service=None)._fallback_classification(_task(title, content))


@pytest.mark.parametrize(
    "title,content,expected",
    [
        ("ログインできない", "パスワードを入れても認証に失敗します", "tech_trouble"),
        ("請求金額について", "先月の請求書の内訳を教えてください", "billing"),
        ("機能の要望", "グラフの色を選べる機能を追加してほしい", "feedback"),
        ("会議室の予約", "明日の会議室を予約してください", "other"),
    ],
)
def test_フォールバック分類は新6区分の名前を返す(title, content, expected):
    result = _fallback(title, content)
    assert result["category"] == expected
    assert result["category"] in VALID
    assert result["fallback"] is True


def test_フォールバック分類が旧体系の名前を返さない():
    old_names = {"technical_issue", "billing_question", "feature_request", "bug_report"}
    for title, content in [("ログイン", "login error"), ("請求", "billing invoice"), ("要望", "feature request")]:
        assert _fallback(title, content)["category"] not in old_names
