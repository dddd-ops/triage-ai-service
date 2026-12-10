"""回答案プロンプトの根拠整形（番号付き）と sources の形の確認（API 不要）。"""

from app.prompts.task_prompts import ResponseGenerationPromptTemplate, build_evidence

CTX = {
    "similar_tickets": [
        {
            "id": "T07",
            "title": "CSVエクスポートのやり方",
            "content": "集計結果をCSVで出したい",
            "category": "how_to",
            "resolution_summary": "出力メニューを案内して解決",
            "resolution_time_hours": 1.0,
            "similarity_score": 0.71,
        },
    ],
    "knowledge_context": {
        "relevant_articles": [
            {
                "id": "KB-005",
                "title": "データエクスポート方法",
                "content": "1. 設定→データ管理\n2. エクスポート",
                "category": "how_to",
                "tags": [],
                "updated_at": "2026-06-01",
                "similarity": 0.66,
            },
        ],
        "popular_solutions": [],
        "suggested_categories": [],
    },
}


def test_根拠は番号と類似度つきで並ぶ():
    text, sources = build_evidence(CTX)
    assert "[T07] 類似度0.71 過去チケット「CSVエクスポートのやり方」" in text
    assert "当時の解決: 出力メニューを案内して解決" in text
    assert "[KB-005] 類似度0.66 ナレッジ「データエクスポート方法」" in text
    assert [s["id"] for s in sources] == ["T07", "KB-005"]
    assert sources[0]["kind"] == "ticket" and sources[1]["kind"] == "article"
    assert "出力メニューを案内して解決" in sources[0]["text"]  # 根拠照合に使う本文
    assert "設定→データ管理" in sources[1]["text"]


def test_根拠がなければ書かない指示だけ入る():
    text, sources = build_evidence({"similar_tickets": [], "knowledge_context": {"relevant_articles": []}})
    assert sources == []
    assert "参考にできる根拠はありません" in text


def test_プロンプトにルール7と8がある():
    tpl = ResponseGenerationPromptTemplate.create()
    system_text = tpl.messages[0].prompt.template
    assert "根拠に書かれていない電話番号・URL・金額・日付は書かない" in system_text
    assert "[KB-005] のように" in system_text
    assert "estimated_resolution_time" in system_text and "日本語で" in system_text
