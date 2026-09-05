"""
タスク実行用プロンプトテンプレート
"""

import json
from typing import Dict, Any, List
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from app.core.quality_config import CLASSIFICATION_EXAMPLES, QUALITY_THRESHOLDS


class ClassificationPromptTemplate:
    """カテゴリ分類用プロンプトテンプレート"""

    @staticmethod
    def create() -> ChatPromptTemplate:
        """分類用プロンプトテンプレートを作成"""
        valid_categories = QUALITY_THRESHOLDS["classification"]["valid_categories"]
        categories_str = ", ".join(valid_categories)

        # Few-shot examplesを構築
        examples_text = "\n\n".join([
            f"Example {i+1}:\nInput: {ex['input']['title']} - {ex['input']['content']}\nOutput: {json.dumps(ex['output'], ensure_ascii=False)}"
            for i, ex in enumerate(CLASSIFICATION_EXAMPLES)
        ])
        # LangChainのテンプレートは波括弧を変数記号として解釈するため、
        # 例文中のJSONに含まれる波括弧は二重にしてエスケープする
        examples_text = examples_text.replace("{", "{{").replace("}", "}}")

        # 2026-09-01 新体系：分類は「話題のラベリング」ではなく「どのチームに回すか」の判断
        system_template = f"""You are a support ticket ROUTING classifier. Your job is not to describe the topic — it is to decide WHICH TEAM'S INBOX this ticket belongs in.

Categories (and the team each routes to):
- tech_trouble: something is broken, erroring, or unavailable -> Technical Support
- billing: money matters (charges, invoices, refunds, billing disputes) -> Billing Team
- account_procedure: account operations the user asks to perform (cancellation, 2FA reset, email change, permissions, plan changes) -> Account Management
- how_to: how to use an existing feature, product specs, where documentation is, operational information (e.g., maintenance schedules) -> First-line Support
- feedback: requests for new features or improvements -> Product Team
- other: sales inquiries and quotes, partnership, requests about support staff themselves (e.g., change my representative), administrative document requests (e.g., formal incident reports), anything that fits none of the above

Routing rules (apply in order):
1. If something is not working and the CAUSE IS UNCLEAR, choose tech_trouble — Technical Support will diagnose. Unexpected changes in display, language, or behavior that the user did not configure are tech_trouble, not how_to. Choose account_procedure only when the cause is clearly an account procedure (e.g., lost 2FA device after changing phones).
2. If multiple topics appear, classify by the STRONGEST claim: explicit dispute/demand (refund, protest) > blocking problem (work is stopped) > procedure request > question > wish.
3. "I cannot find feature X" usually means the user needs guidance (how_to), NOT a feature request. Choose feedback only when the user asks for something that does not exist in the product.

Flags (attributes, not categories — include every one that applies):
- reproduction_steps: the ticket includes steps to reproduce the problem
- api_integration: the INQUIRER is a developer or asks about API / system integration (not "engineering will fix this")
- complaint: explicit protest or demand about money or support handling. Mere requests for explanation, or dissatisfaction with product features, do NOT qualify. In Japanese, a protest is often phrased as a polite request; a polite request to replace the representative, or a polite request for the person in charge (責任者) to explain, also qualifies as complaint

{examples_text}

Return a JSON object with the following structure:
{{{{
    "category": "one of {categories_str}",
    "confidence": 0.0-1.0,
    "flags": ["zero or more of: reproduction_steps, api_integration, complaint"],
    "reasoning": "brief explanation in Japanese, citing the routing rule you applied if any"
}}}}"""

        human_template = """Classify the following ticket:

Title: {ticket_title}
Content: {ticket_content}

{context_info}"""

        return ChatPromptTemplate.from_messages([
            ("system", system_template),
            ("human", human_template)
        ])

    @staticmethod
    def format_context(context: Dict[str, Any]) -> str:
        """コンテキスト情報をフォーマット"""
        context_parts = []

        if context:
            customer_context = context.get("customer_context", {})
            if customer_context.get("profile"):
                profile = customer_context["profile"]
                context_parts.append(
                    f"Customer: {profile.get('name', 'Unknown')} (Tier: {profile.get('tier', 'standard')})"
                )

            similar_tickets = context.get("similar_tickets", [])
            if similar_tickets:
                context_parts.append(f"Similar tickets found: {len(similar_tickets)}")

        return "\n".join(context_parts) if context_parts else ""


class SentimentPromptTemplate:
    """感情分析用プロンプトテンプレート"""

    @staticmethod
    def create() -> ChatPromptTemplate:
        """感情分析用プロンプトテンプレートを作成"""
        valid_labels = QUALITY_THRESHOLDS["sentiment"]["valid_labels"]
        labels_str = ", ".join(valid_labels)

        # 2026-09-01 改訂：測る対象を「困り・怒りの度合い」と定義し、日本語の丁寧語バイアス対策を明記
        system_template = f"""You are a sentiment analyst for Japanese customer-support tickets. You measure ONE thing: how troubled or angry the customer actually is — NOT how polite the writing is.

Valid labels: {labels_str}

Critical rules for Japanese text:
1. Politeness is the default register of Japanese business writing. Polite phrases like 「教えてください」「お願いします」「よろしくお願いいたします」 do NOT indicate positive sentiment. A purely informational question written politely is neutral.
2. Japanese customers often express strong dissatisfaction in calm, formal language. Judge by substance, not tone: refund demands, protests, deadlines, repeated contacts, or business damage mean negative / very_negative even when phrased politely.
3. positive / very_positive require actual appreciation, praise, or enthusiasm — not mere courtesy.

Calibration examples:
- 「設定方法を教えていただけますでしょうか。よろしくお願いいたします。」 → neutral (polite but purely informational)
- 「何度も連絡していますが改善されません。今月中に解決しない場合は契約を見直します。」 → very_negative (calm wording, strong protest)
- 「いつも助かっています。今回の改善も素晴らしいです。」 → very_positive (actual praise)
- 「注文していないオプションの料金が含まれています。該当分の返金を求めます。」 → very_negative (a refund demand is a claim of harm, even in calm wording)
- 「サポートのおかげで無事解決しました。感謝しています。」 → very_positive (explicit thanks for a resolved issue)
- 「事業が好調で利用者が増えたため、プランの詳細を教えてください。」 → neutral (favorable business context does not make an administrative request positive)

Return a JSON object with the following structure:
{{{{
    "overall_score": -1.0 to 1.0 (negative to positive),
    "label": "one of {labels_str}",
    "key_concerns": ["list of specific concerns or issues mentioned"],
    "emotional_tone": "brief description of the emotional tone in Japanese"
}}}}

The label must match the score range:
- very_negative: -1.0 to -0.6
- negative: -0.6 to -0.2
- neutral: -0.2 to 0.2
- positive: 0.2 to 0.6
- very_positive: 0.6 to 1.0"""

        human_template = """Analyze the sentiment of the following support ticket:

Title: {ticket_title}
Content: {ticket_content}

{context_info}"""

        return ChatPromptTemplate.from_messages([
            ("system", system_template),
            ("human", human_template)
        ])

    @staticmethod
    def format_context(context: Dict[str, Any]) -> str:
        """コンテキスト情報をフォーマット"""
        # 感情分析では通常コンテキストは使用しないが、将来の拡張のために用意
        return ""


class UrgencyPromptTemplate:
    """緊急度判定用プロンプトテンプレート"""

    @staticmethod
    def create() -> ChatPromptTemplate:
        """緊急度判定用プロンプトテンプレートを作成"""
        valid_levels = QUALITY_THRESHOLDS["urgency"]["valid_levels"]
        levels_str = ", ".join(valid_levels)

        # 2026-09-01 設計変更：緊急度レベルはLLMに決めさせない（SLA表が決める）。
        # LLMの仕事は本文からの「事実の抽出」のみ。ティアもここでは考慮させない
        # （旧実装はプロンプトとルール補正でティアを二重計上していた）。
        _ = levels_str  # レベル一覧はSLA表側で管理（未使用）
        system_template = """You are a fact extractor for support-ticket urgency assessment. Do NOT decide the urgency level — a fixed SLA table outside the AI does that. Your only job is to read the ticket and report facts.

impact_level (choose exactly one):
- L4: the customer's ORGANIZATION cannot work (organization-wide outage)
- L3: an individual's work is STOPPED, or the service is effectively unusable for them (cannot log in, screens unreadable in a foreign language)
- L2: work is impaired but still possible (slow, one operation fails, workaround exists, hard-to-use UI)
- L1: no impact on work: a question, a procedure request, an information request
- L0: a wish or thanks with no deadline (feature request without work impact, gratitude)

Other facts:
- explicit_deadline: true only for a same-day or next-day deadline, or an explicit rush expression ("today", "by this afternoon", "急ぎ"). A future scheduled date (e.g. "来月から", "月末に") is NOT a deadline -> false
- data_loss: true if data was lost or an irreversible loss is described
- dispute: true if there is an explicit protest or demand about money or support handling (refund demand, billing protest, request to replace the support representative). In Japanese, a protest is often phrased as a polite request; a polite request to replace the representative, or a polite request for the person in charge (責任者) to explain, also counts as dispute

Notes:
- Judge by impact, not by request form: a feature request describing real work impact is L2 or higher.
- Calm or polite wording does not reduce impact.
- Ignore customer tier entirely; it is applied outside the AI.

Return a JSON object with the following structure:
{{
    "impact_level": "one of L0, L1, L2, L3, L4",
    "explicit_deadline": true or false,
    "data_loss": true or false,
    "dispute": true or false,
    "reasoning": "brief explanation in Japanese"
}}"""

        human_template = """Assess the urgency of the following support ticket:

Title: {ticket_title}
Content: {ticket_content}

{context_info}"""

        return ChatPromptTemplate.from_messages([
            ("system", system_template),
            ("human", human_template)
        ])

    @staticmethod
    def format_context(context: Dict[str, Any]) -> str:
        """コンテキスト情報をフォーマット"""
        context_parts = []

        if context:
            customer_context = context.get("customer_context", {})
            if customer_context.get("profile"):
                customer_tier = customer_context["profile"].get("tier", "standard")
                context_parts.append(f"Customer Tier: {customer_tier}")

            billing_context = context.get("billing_context", {})
            if billing_context.get("subscription_status"):
                context_parts.append(f"Subscription Status: {billing_context['subscription_status']}")

        return "\n".join(context_parts) if context_parts else ""


class ResponseGenerationPromptTemplate:
    """回答案生成用プロンプトテンプレート"""

    @staticmethod
    def create() -> ChatPromptTemplate:
        """回答案生成用プロンプトテンプレートを作成"""
        system_template = """You are a helpful customer support agent. Generate empathetic, clear, and actionable responses to customer support tickets. Use the provided context (customer information, similar ticket resolutions, knowledge base articles) to create helpful responses.

回答の要件:
1. 共感的なトーンで始める（顧客の感情に寄り添う）
2. 問題を理解していることを示す
3. 具体的な解決手順を提供（ステップバイステップ）
4. 必要に応じて、類似チケットの解決策やナレッジベース記事を参照
5. 追加のサポートが必要な場合は、次のステップを提示
6. 日本語で回答

Return a JSON object with the following structure:
{{
    "response": "complete response text in Japanese",
    "tone": "empathetic|professional|friendly",
    "steps": ["step 1", "step 2", ...],
    "next_actions": ["suggested next actions"],
    "estimated_resolution_time": "estimated time to resolve",
    "confidence": 0.0-1.0
}}"""

        human_template = """以下のサポートチケットに対して、共感的で具体的な回答を生成してください。

チケット:
タイトル: {ticket_title}
内容: {ticket_content}

{context_info}"""

        return ChatPromptTemplate.from_messages([
            ("system", system_template),
            ("human", human_template)
        ])

    @staticmethod
    def format_context(context: Dict[str, Any]) -> str:
        """コンテキスト情報をフォーマット"""
        context_parts = []

        if context:
            # 顧客情報
            customer_context = context.get("customer_context", {})
            if customer_context.get("profile"):
                profile = customer_context["profile"]
                customer_info = f"""
顧客情報:
- 名前: {profile.get('name', 'Unknown')}
- 会社: {profile.get('company', 'Unknown')}
- ティア: {profile.get('tier', 'standard')}
- 満足度スコア: {profile.get('satisfaction_score', 0.0)}
"""
                context_parts.append(customer_info)

            # 類似チケットの解決策
            similar_tickets = context.get("similar_tickets", [])
            if similar_tickets:
                similar_info = "\n類似チケットの解決策:\n"
                for ticket in similar_tickets[:3]:  # 最大3件
                    if ticket.get("resolution_summary"):
                        similar_info += f"- {ticket.get('title', 'Unknown')}: {ticket.get('resolution_summary', '')}\n"
                context_parts.append(similar_info)

            # ナレッジベース記事
            knowledge_context = context.get("knowledge_context", {})
            relevant_articles = knowledge_context.get("relevant_articles", [])
            if relevant_articles:
                knowledge_info = "\n関連ナレッジベース記事:\n"
                for article in relevant_articles[:3]:
                    knowledge_info += f"- {article.get('title', 'Unknown')}: {article.get('content', '')[:200]}...\n"
                context_parts.append(knowledge_info)

        return "".join(context_parts) if context_parts else ""
