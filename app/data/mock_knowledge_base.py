"""
仮ナレッジベースデータ
実際のナレッジベースがない場合のフォールバック用
"""

from typing import List, Dict, Any


MOCK_KNOWLEDGE_ARTICLES: List[Dict[str, Any]] = [
    {
        "id": "KB-001",
        "title": "ログインできない場合の対処法",
        "category": "technical_issue",
        "content": """
ログインできない場合、以下の手順を試してください：

1. パスワードの確認
   - 大文字・小文字の区別を確認
   - スペースや特殊文字が含まれていないか確認

2. ブラウザのキャッシュをクリア
   - ブラウザの設定からキャッシュをクリア
   - シークレットモードで試す

3. パスワードリセット
   - 「パスワードを忘れた場合」からリセット
   - 新しいパスワードで再ログイン

4. それでも解決しない場合
   - サポートチームにお問い合わせください
   - エラーメッセージのスクリーンショットを添付してください
        """.strip(),
        "tags": ["login", "authentication", "password"],
        "popularity_score": 0.95,
        "resolution_rate": 0.85
    },
    {
        "id": "KB-002",
        "title": "請求書の確認方法",
        "category": "billing_question",
        "content": """
請求書の確認は以下の手順で行えます：

1. ダッシュボードにログイン
2. 「請求」セクションを開く
3. 確認したい期間を選択
4. PDFダウンロードまたは画面表示

請求に関する質問は、サポートチームまでお問い合わせください。
        """.strip(),
        "tags": ["billing", "invoice", "payment"],
        "popularity_score": 0.80,
        "resolution_rate": 0.90
    },
    {
        "id": "KB-003",
        "title": "パスワードリセット手順",
        "category": "account_issue",
        "content": """
パスワードをリセットする方法：

1. ログイン画面で「パスワードを忘れた場合」をクリック
2. 登録メールアドレスを入力
3. メールに送信されたリンクをクリック
4. 新しいパスワードを設定（8文字以上、英数字含む）

セキュリティのため、パスワードは定期的に変更することをお勧めします。
        """.strip(),
        "tags": ["password", "reset", "account"],
        "popularity_score": 0.75,
        "resolution_rate": 0.88
    },
    {
        "id": "KB-004",
        "title": "支払い方法の変更",
        "category": "billing_question",
        "content": """
支払い方法を変更する手順：

1. アカウント設定を開く
2. 「支払い情報」セクションを選択
3. 「支払い方法を変更」をクリック
4. 新しいクレジットカード情報を入力
5. 確認して保存

変更は即座に反映されます。次回の請求から新しい支払い方法が使用されます。
        """.strip(),
        "tags": ["payment", "billing", "credit_card"],
        "popularity_score": 0.70,
        "resolution_rate": 0.85
    },
    {
        "id": "KB-005",
        "title": "データエクスポート方法",
        "category": "product_inquiry",
        "content": """
データをエクスポートする方法：

1. ダッシュボードにログイン
2. 「設定」→「データ管理」を開く
3. 「エクスポート」ボタンをクリック
4. エクスポート形式を選択（CSV、JSON）
5. エクスポート範囲を指定
6. 「エクスポート開始」をクリック

エクスポートには数分かかる場合があります。完了後、メールで通知されます。
        """.strip(),
        "tags": ["export", "data", "backup"],
        "popularity_score": 0.65,
        "resolution_rate": 0.80
    },
    {
        "id": "KB-006",
        "title": "通知設定の変更",
        "category": "product_inquiry",
        "content": """
通知設定を変更する方法：

1. アカウント設定を開く
2. 「通知設定」セクションを選択
3. 通知タイプごとに設定：
   - メール通知：ON/OFF
   - プッシュ通知：ON/OFF
   - 通知頻度：即時/日次/週次
4. 変更を保存

通知設定は即座に反映されます。
        """.strip(),
        "tags": ["notification", "settings", "preferences"],
        "popularity_score": 0.60,
        "resolution_rate": 0.75
    },
    {
        "id": "KB-007",
        "title": "APIキーの生成と管理",
        "category": "technical_issue",
        "content": """
APIキーを生成・管理する方法：

1. 開発者設定を開く
2. 「APIキー」セクションを選択
3. 「新しいAPIキーを生成」をクリック
4. キー名と権限を設定
5. 生成されたキーをコピー（一度しか表示されません）

セキュリティのため、APIキーは定期的にローテーションしてください。
        """.strip(),
        "tags": ["api", "developer", "security"],
        "popularity_score": 0.55,
        "resolution_rate": 0.70
    }
]


def get_knowledge_articles_by_category(category: str) -> List[Dict[str, Any]]:
    """カテゴリでナレッジ記事を検索"""
    return [article for article in MOCK_KNOWLEDGE_ARTICLES if article["category"] == category]


def get_knowledge_articles_by_tags(tags: List[str]) -> List[Dict[str, Any]]:
    """タグでナレッジ記事を検索"""
    return [
        article for article in MOCK_KNOWLEDGE_ARTICLES
        if any(tag in article["tags"] for tag in tags)
    ]


def get_popular_knowledge_articles(limit: int = 5) -> List[Dict[str, Any]]:
    """人気のナレッジ記事を取得"""
    sorted_articles = sorted(
        MOCK_KNOWLEDGE_ARTICLES,
        key=lambda x: x["popularity_score"],
        reverse=True
    )
    return sorted_articles[:limit]


def search_knowledge_articles(query: str, limit: int = 10) -> List[Dict[str, Any]]:
    """
    クエリでナレッジ記事を検索（簡易版）
    実際の実装では、ベクトル検索や全文検索を使用
    """
    query_lower = query.lower()
    results = []

    for article in MOCK_KNOWLEDGE_ARTICLES:
        score = 0.0

        # タイトルマッチ
        if query_lower in article["title"].lower():
            score += 0.5

        # コンテンツマッチ
        if query_lower in article["content"].lower():
            score += 0.3

        # タグマッチ
        for tag in article["tags"]:
            if query_lower in tag.lower():
                score += 0.2
                break

        if score > 0:
            article_copy = article.copy()
            article_copy["relevance_score"] = score
            results.append(article_copy)

    # 関連度スコアでソート
    results.sort(key=lambda x: x["relevance_score"], reverse=True)

    return results[:limit]
