"""
品質評価基準と閾値の設定
"""

from typing import Dict, Any, Tuple


# 品質評価の閾値設定
QUALITY_THRESHOLDS: Dict[str, Dict[str, Any]] = {
    "classification": {
        "min_confidence": 0.7,
        "require_reasoning": True,
        # 2026-09-01 再設計：軸を「どのチームに回すか」に統一（カテゴリ再設計案.html）
        # technical_issue + bug_report は tech_trouble に統合（再現手順はフラグに降格）
        "valid_categories": [
            "tech_trouble",         # 技術トラブル（動かない・エラー・障害）→ 技術サポート
            "billing",              # 請求・支払い（金額・明細・返金）→ 請求担当
            "account_procedure",    # アカウント手続き（解約・2FA・契約変更）→ アカウント管理
            "how_to",               # 使い方の質問（操作・仕様・ドキュメント）→ 一次サポート
            "feedback",             # 要望（機能要望・改善提案）→ プロダクト
            "other"                 # その他（営業・提携など）
        ],
        "valid_flags": [
            "reproduction_steps",   # 再現手順あり
            "api_integration",      # API・システム連携の問合せ（問い合わせ主が開発者）
                                    # 旧名 developer は「開発チームが直す案件」とも読めて誤用された（2026-09-01裁定で改名）
            "complaint"             # 強い不満・エスカレーション
        ]
    },
    "sentiment": {
        "min_score_range": (-1.0, 1.0),
        "label_consistency_check": True,
        "valid_labels": [
            "very_negative",
            "negative",
            "neutral",
            "positive",
            "very_positive"
        ]
    },
    "urgency": {
        "min_score_range": (0.0, 1.0),
        "valid_levels": ["low", "medium", "high", "critical"],
        "level_score_mapping": {
            "low": (0.0, 0.3),
            "medium": (0.3, 0.6),
            "high": (0.6, 0.8),
            "critical": (0.8, 1.0)
        }
    },
    "response_generation": {
        "min_length": 100,
        "max_length": 2000,
        # 手順（steps）が必須になる分類。2026-12-02 No.65：以前は require_steps=True の一律で、
        # 案内だけで足りる問合せ（電話番号の案内など）でも steps 欠落が致命×修正可能になり再試行が走っていた。
        # 使い方（how_to）と技術トラブル（tech_trouble）だけ必須。分類が未実行のときも必須にしない
        "steps_required_categories": ["how_to", "tech_trouble"],
        "tone_check": True,
        "require_empathy": True,
        "min_helpfulness_score": 0.7,
        "min_confidence": 0.7  # モデル自信度の下限。有用性(min_helpfulness_score)とは別指標
    },
    "similar_tickets": {
        "min_similarity_score": 0.5,
        "max_results": 5
    }
}


# 旧LLM評価閾値は2026-09-02の合否再設計で廃止（参照0件の死に設定だった）


# OpenAI API設定
# モデル名はここには置かない。.env の OPENAI_MODEL（app/core/config.py の settings.OPENAI_MODEL）が唯一の出どころ。
# 2026-09-14 まで "model": "gpt-3.5-turbo" をここに持っており、.env の gpt-4o-mini が効いていなかった（No.71・2026-11-25 修正）
OPENAI_CONFIG: Dict[str, Any] = {
    "temperature": 0.0,  # 一貫性のため低め
    "max_tokens": 2000,
    "json_mode": True,  # JSON構造化出力
    "timeout": 30.0,
    "max_retries": 3
}


# カテゴリ分類のFew-shot examples
CLASSIFICATION_EXAMPLES = [
    # 2026-09-01 新体系用に刷新。境界ルールを教える例を優先。
    # 注意：正解セット（正解セット_ラベル付け.xlsx）の10件と同じ文面は使わない（測定の汚染防止）
    {
        "input": {
            "title": "画面が固まって操作できない",
            "content": "データ一覧を開くと画面が固まり、何もクリックできなくなります。原因は分かりません。"
        },
        "output": {
            "category": "tech_trouble",
            "confidence": 0.95,
            "flags": [],
            "reasoning": "動作しない問題で原因不明のため、技術サポートで切り分ける（ルール1）"
        }
    },
    {
        "input": {
            "title": "請求への不服と接続の不調",
            "content": "先月分の請求金額に納得できません。差額の返金を求めます。ここ数日はログインも不安定です。"
        },
        "output": {
            "category": "billing",
            "confidence": 0.9,
            "flags": ["complaint"],
            "reasoning": "返金要求（不服の表明）が最も強い訴えのため billing を主分類にする（ルール2）"
        }
    },
    {
        "input": {
            "title": "レポートの共有方法",
            "content": "作成したレポートをチームに共有したいのですが、共有ボタンが見当たりません。"
        },
        "output": {
            "category": "how_to",
            "confidence": 0.85,
            "flags": [],
            "reasoning": "既存機能の使い方が分からない状態。機能が見つからない＝機能要望ではない（ルール3）"
        }
    },
    {
        "input": {
            "title": "登録メールアドレスの変更",
            "content": "会社のドメイン変更に伴い、登録メールアドレスを変更したいです。手順を教えてください。"
        },
        "output": {
            "category": "account_procedure",
            "confidence": 0.9,
            "flags": [],
            "reasoning": "アカウントに対する手続きの依頼"
        }
    },
    {
        "input": {
            "title": "グラフの配色を選ばせてほしい",
            "content": "レポートのグラフの色を自分で選べるようにしてほしいです。今は固定のようです。"
        },
        "output": {
            "category": "feedback",
            "confidence": 0.9,
            "flags": [],
            "reasoning": "現在存在しない機能の追加要望"
        }
    },
    {
        "input": {
            "title": "先日の対応について",
            "content": "先日お問い合わせした件のご回答に納得できかねます。恐れ入りますが、責任者の方からご説明いただけますでしょうか。"
        },
        "output": {
            "category": "other",
            "confidence": 0.9,
            "flags": ["complaint"],
            "reasoning": "丁寧な依頼形だが、対応への不服と責任者説明の要求（ルール2の不服・要求）"
        }
    }
]


# 感情分析のラベル範囲マッピング
# 緊急度SLA表（2026-09-01 設計・ユーザー確定）
# 緊急度はLLMに決めさせない。LLMは影響度等の「事実」を抽出し、この表で機械的にレベルを引く。
# ティアの意味（仮決め・確定）：排他的3プラン。premiumは上位プランであって優先権ではない。
# 優先対応は同一緊急度内の並び順（将来の運用設計）で扱う。緊急度は業務影響の絶対尺度に保つ。
# enterpriseのL2だけ1段高いのは「偉いから」ではなく「大組織の支障は影響の総量が客観的に大きいから」。
URGENCY_SLA_TABLE: Dict[str, Dict[str, str]] = {
    "L4": {"standard": "critical", "premium": "critical", "enterprise": "critical"},  # 組織の業務停止
    "L3": {"standard": "high",     "premium": "high",     "enterprise": "high"},      # 個人の業務停止
    "L2": {"standard": "medium",   "premium": "medium",   "enterprise": "high"},      # 支障あり・回避可
    "L1": {"standard": "medium",   "premium": "medium",   "enterprise": "medium"},    # 質問・手続き
    "L0": {"standard": "low",      "premium": "low",      "enterprise": "low"},       # 要望・感謝
}

# 修正ルール（表の後に適用する順で記載）
#  1. dispute（金銭・対応への不服）→ 最低 high
#  2. explicit_deadline（当日・明示的な期限）→ 1段上げ（上限 critical）
#  3. data_loss（データ喪失・不可逆の損失）→ ティア問わず critical
URGENCY_LEVEL_ORDER = ["low", "medium", "high", "critical"]
URGENCY_LEVEL_SCORES = {"low": 0.15, "medium": 0.45, "high": 0.7, "critical": 0.9}


# 回答案の期待トーン（2026-12-02 No.64・ユーザー決定で2値）
# 期待トーンはモデルの自己申告（result["tone"]）ではなく、感情ラベルから機械的に決める。
# 困っている・怒っている（negative 系）→ empathetic（共感して寄り添う）、
# それ以外（neutral・positive 系・感情が未実行）→ professional（丁寧で簡潔な事務的な文）。
# friendly は落とした：業務のサポート回答で「親しげ」を狙う場面が無く、評価の軸を増やすだけだった。
TONE_BY_SENTIMENT: Dict[str, str] = {
    "very_negative": "empathetic",
    "negative": "empathetic",
    "neutral": "professional",
    "positive": "professional",
    "very_positive": "professional",
}
DEFAULT_EXPECTED_TONE = "professional"


def expected_tone_for(sentiment_label) -> str:
    """感情ラベルから回答案の期待トーンを引く。未実行（None）や未知のラベルは既定の professional"""
    return TONE_BY_SENTIMENT.get(sentiment_label or "", DEFAULT_EXPECTED_TONE)


SENTIMENT_LABEL_RANGES: Dict[str, Tuple[float, float]] = {
    "very_negative": (-1.0, -0.6),
    "negative": (-0.6, -0.2),
    "neutral": (-0.2, 0.2),
    "positive": (0.2, 0.6),
    "very_positive": (0.6, 1.0)
}


def validate_sentiment_label_score(label: str, score: float) -> bool:
    """感情ラベルとスコアの一貫性をチェック"""
    if label not in SENTIMENT_LABEL_RANGES:
        return False
    min_score, max_score = SENTIMENT_LABEL_RANGES[label]
    return min_score <= score <= max_score


def validate_urgency_level_score(level: str, score: float) -> bool:
    """緊急度レベルとスコアの一貫性をチェック"""
    level_mapping = QUALITY_THRESHOLDS["urgency"]["level_score_mapping"]
    if level not in level_mapping:
        return False
    min_score, max_score = level_mapping[level]
    return min_score <= score <= max_score
