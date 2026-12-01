"""
Task Executor Agent - タスク実行AIエージェント
OpenAI APIを使用して、チケット分析タスクを実行する
"""

import time
import json
from typing import Dict, Any, Optional
from datetime import datetime
from loguru import logger

from app.services.openai_service import OpenAIService
from app.core.config import settings
from app.models.agent_schemas import Task, TaskResult, AgentFeedback
from app.models.context_schemas import EnrichedTicketContext
from app.prompts.task_prompts import (
    ClassificationPromptTemplate,
    SentimentPromptTemplate,
    UrgencyPromptTemplate,
    ResponseGenerationPromptTemplate,
    build_evidence
)


class TaskExecutorAgent:
    """タスク実行AIエージェント"""

    def __init__(self, openai_service: OpenAIService, bedrock_service: Optional[Any] = None):
        self.openai_service = openai_service
        self.logger = logger
        # 分類の呼び先を Bedrock にしたとき（CLASSIFICATION_PROVIDER=bedrock）だけ使う係。
        # テストでは代役を注入する。実物は初回の分類時に作る（AWS の資格情報はその時点で解決される）
        self._bedrock_service = bedrock_service
        # 直近のタスクで使ったモデルと消費トークン（TaskResult に載せる。Bedrock 経路のみ記録）
        self._model_used: Optional[str] = None
        self._tokens_used: Optional[int] = None
        # 分類がフォールバックに落ちたときの理由（直近1件）。成功時は None
        self.last_classification_error: Optional[str] = None

    def _bedrock(self) -> Any:
        """Claude を呼ぶ係を返す。呼び先が anthropic なら Claude API 直結版、bedrock なら Bedrock 版"""
        if self._bedrock_service is None:
            from app.services.bedrock_service import BedrockService, ClaudeApiService
            if settings.CLASSIFICATION_PROVIDER == "anthropic":
                self._bedrock_service = ClaudeApiService()
            else:
                self._bedrock_service = BedrockService()
        return self._bedrock_service

    async def execute_task(self, task: Task, feedback: Optional[AgentFeedback] = None) -> TaskResult:
        """
        タスクを実行

        Args:
            task: 実行するタスク
            feedback: 前回の評価結果からのフィードバック（再実行時）

        Returns:
            TaskResult: タスク実行結果
        """
        start_time = time.time()
        task_id = task.id

        self.logger.info("Task executor started", task_id=task_id, task_type=task.type)
        self._model_used = None
        self._tokens_used = None
        self.last_classification_error = None

        try:
            # フィードバックがある場合は、それを考慮してプロンプトを調整
            prompt = self._build_prompt(task, feedback)

            # タスクタイプに応じた実行（再試行時は feedback を渡し、前回の指摘を LLM に届ける・No.72）
            if task.type == "classification":
                result = await self._execute_classification(task, prompt, feedback)
            elif task.type == "sentiment":
                result = await self._execute_sentiment(task, prompt, feedback)
            elif task.type == "urgency":
                result = await self._execute_urgency(task, prompt, feedback)
            elif task.type == "similar_tickets":
                result = await self._execute_similar_tickets(task, prompt)
            elif task.type == "response_generation":
                result = await self._execute_response_generation(task, prompt, feedback)
            elif task.type == "comprehensive":
                result = await self._execute_comprehensive(task, prompt)
            else:
                raise ValueError(f"Unknown task type: {task.type}")

            execution_time_ms = int((time.time() - start_time) * 1000)

            # metadataに元のチケット情報を追加（品質評価で使用）
            # analysis_results は司令塔が渡した「先に済んだ分析の結果」。評価器が回答案の
            # 期待トーン（感情ラベル）と手順の要否（分類）を決めるのに読む（No.64・65）
            metadata = {
                "ticket_id": task.ticket_id,
                "ticket_title": task.ticket_title,
                "ticket_content": task.ticket_content,
                "task_type": task.type,
                "analysis_results": dict((task.context or {}).get("analysis_results") or {}),
            }

            task_result = TaskResult(
                task_id=task_id,
                success=True,
                result=result,
                execution_time_ms=execution_time_ms,
                tokens_used=self._tokens_used,
                model_used=self._model_used,
                timestamp=datetime.utcnow(),
                metadata=metadata
            )

            self.logger.info(
                "Task executor completed",
                task_id=task_id,
                execution_time_ms=execution_time_ms
            )

            return task_result

        except Exception as e:
            execution_time_ms = int((time.time() - start_time) * 1000)

            self.logger.error(
                "Task executor failed",
                task_id=task_id,
                error=str(e),
                execution_time_ms=execution_time_ms
            )

            return TaskResult(
                task_id=task_id,
                success=False,
                error=str(e),
                execution_time_ms=execution_time_ms,
                timestamp=datetime.utcnow()
            )

    @staticmethod
    def _feedback_text(feedback: Optional[AgentFeedback], label: str = "前回の結果への指摘（必ず直すこと）") -> str:
        """再試行時に LLM へ渡す「前回の指摘」の文。context_info の末尾に連結する。
        2026-12-02 No.72：回答案だけが持っていた仕組みを分類・緊急度・感情にも広げた
        （LangChain 経路はテンプレ変数しか渡さないため、_build_prompt の文は届いていなかった）。
        初回（feedback なし）や合格の評価では空文字を返す"""
        if feedback and not feedback.passed and feedback.specific_issues:
            return f"\n\n{label}:\n" + "\n".join(f"- {issue}" for issue in feedback.specific_issues)
        return ""

    def _build_prompt(self, task: Task, feedback: Optional[AgentFeedback]) -> str:
        """プロンプト構築（フィードバックを考慮）"""
        base_prompt = f"""
Analyze the following support ticket:
Title: {task.ticket_title}
Content: {task.ticket_content}
"""

        # コンテキスト情報を追加
        if task.context:
            context = task.context
            if isinstance(context, dict):
                if context.get("customer_context"):
                    customer = context["customer_context"]
                    if customer.get("profile"):
                        base_prompt += f"\nCustomer: {customer['profile'].get('name', 'Unknown')} (Tier: {customer['profile'].get('tier', 'standard')})\n"

            if context.get("similar_tickets"):
                base_prompt += f"\nSimilar tickets found: {len(context['similar_tickets'])}\n"

        # フィードバックがある場合は追加
        if feedback and not feedback.passed:
            base_prompt += f"\n\nPrevious feedback:\n{feedback.feedback_message}\n"
            if feedback.specific_issues:
                base_prompt += f"Issues to address:\n" + "\n".join(f"- {issue}" for issue in feedback.specific_issues)
            if feedback.suggested_improvements:
                base_prompt += f"\nSuggested improvements:\n" + "\n".join(f"- {improvement}" for improvement in feedback.suggested_improvements)
            base_prompt += "\n\nPlease improve your analysis based on the feedback above.\n"

        return base_prompt.strip()

    async def _execute_classification(
        self, task: Task, prompt: str, feedback: Optional[AgentFeedback] = None
    ) -> Dict[str, Any]:
        """分類タスク実行（LLM使用、LangChain対応）"""
        from app.core.quality_config import QUALITY_THRESHOLDS

        # 有効なカテゴリリスト
        valid_categories = QUALITY_THRESHOLDS["classification"]["valid_categories"]
        feedback_text = self._feedback_text(feedback)

        try:
            # 2026-09-14 第2期-4：分類だけ Bedrock（Claude）へ差し替えられる。
            # 同じプロンプト（ClassificationPromptTemplate）を bedrock_service 側で展開して渡す。
            # 以降のバリデーション（カテゴリの妥当性・信頼度の範囲）は OpenAI 経路と共通
            if settings.CLASSIFICATION_PROVIDER in ("bedrock", "anthropic"):
                context_info = ClassificationPromptTemplate.format_context(task.context or {}) + feedback_text
                reply = await self._bedrock().classify(
                    ticket_title=task.ticket_title,
                    ticket_content=task.ticket_content,
                    context_info=context_info,
                )
                response = reply.data
                self._model_used = reply.model
                self._tokens_used = reply.total_tokens

            # LangChainを使用する場合
            elif settings.USE_LANGCHAIN and hasattr(self.openai_service, 'langchain_service'):
                # プロンプトテンプレートを作成
                prompt_template = ClassificationPromptTemplate.create()

                # コンテキスト情報をフォーマット（再試行時は前回の指摘を末尾に連結）
                context_info = ClassificationPromptTemplate.format_context(task.context or {}) + feedback_text

                # LangChainチェーンを実行
                response = await self.openai_service.langchain_service.invoke_chain(
                    prompt_template=prompt_template,
                    input_variables={
                        "ticket_title": task.ticket_title,
                        "ticket_content": task.ticket_content,
                        "context_info": context_info
                    },
                    temperature=0.0,
                    max_tokens=500
                )
            else:
                # 既存の方法（フォールバック）
                from app.core.quality_config import CLASSIFICATION_EXAMPLES

                # Few-shot examplesを構築
                examples_text = "\n\n".join([
                    f"Example {i+1}:\nInput: {ex['input']['title']} - {ex['input']['content']}\nOutput: {json.dumps(ex['output'], ensure_ascii=False)}"
                    for i, ex in enumerate(CLASSIFICATION_EXAMPLES)
                ])

                system_prompt = """You are a support ticket classification expert. Classify support tickets into appropriate categories based on the ticket content."""

                user_prompt = f"""
{examples_text}

Now classify the following ticket:

Title: {task.ticket_title}
Content: {task.ticket_content}
{feedback_text}

Return a JSON object with the following structure:
{{
    "category": "one of {valid_categories}",
    "confidence": 0.0-1.0,
    "reasoning": "brief explanation in Japanese"
}}
"""

                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]

                response = await self.openai_service.chat_completion_json(
                    messages=messages,
                    temperature=0.0,
                    max_tokens=500
                )

            # バリデーション
            if "category" not in response:
                raise ValueError("Missing 'category' in response")
            if "confidence" not in response:
                raise ValueError("Missing 'confidence' in response")

            # カテゴリの妥当性チェック
            if response["category"] not in valid_categories:
                self.logger.warning(
                    "Invalid category returned, using fallback",
                    category=response["category"],
                    valid_categories=valid_categories
                )
                response["category"] = "other"

            # 信頼度の範囲チェック
            confidence = float(response.get("confidence", 0.5))
            if not (0.0 <= confidence <= 1.0):
                confidence = max(0.0, min(1.0, confidence))
                response["confidence"] = confidence

            return {
                "category": response["category"],
                "confidence": confidence,
                "flags": response.get("flags", []),  # 属性フラグ（再現手順/開発者/クレーム）2026-09-01追加
                "reasoning": response.get("reasoning", "No reasoning provided")
            }

        except Exception as e:
            self.logger.error("Classification failed", error=str(e))
            # フォールバックに落ちた理由を残す（比較スクリプトが結果に記録する。握りつぶすと原因が追えないため）
            self.last_classification_error = f"{type(e).__name__}: {e}"
            # フォールバック: ルールベース分類
            return self._fallback_classification(task)

    async def _execute_sentiment(
        self, task: Task, prompt: str, feedback: Optional[AgentFeedback] = None
    ) -> Dict[str, Any]:
        """感情分析タスク実行（LLM使用、LangChain対応）"""
        from app.core.quality_config import SENTIMENT_LABEL_RANGES, QUALITY_THRESHOLDS

        valid_labels = QUALITY_THRESHOLDS["sentiment"]["valid_labels"]
        feedback_text = self._feedback_text(feedback)

        try:
            # LangChainを使用する場合
            if settings.USE_LANGCHAIN and hasattr(self.openai_service, 'langchain_service'):
                # プロンプトテンプレートを作成
                prompt_template = SentimentPromptTemplate.create()

                # コンテキスト情報をフォーマット（再試行時は前回の指摘を末尾に連結・No.72）
                context_info = SentimentPromptTemplate.format_context(task.context or {}) + feedback_text

                # LangChainチェーンを実行
                response = await self.openai_service.langchain_service.invoke_chain(
                    prompt_template=prompt_template,
                    input_variables={
                        "ticket_title": task.ticket_title,
                        "ticket_content": task.ticket_content,
                        "context_info": context_info
                    },
                    temperature=0.0,
                    max_tokens=500
                )
            else:
                # 既存の方法（フォールバック）
                system_prompt = """You are a sentiment analysis expert. Analyze the sentiment of support tickets and provide accurate sentiment scores and labels."""

                user_prompt = f"""
Analyze the sentiment of the following support ticket:

Title: {task.ticket_title}
Content: {task.ticket_content}
{feedback_text}

Return a JSON object with the following structure:
{{
    "overall_score": -1.0 to 1.0 (negative to positive),
    "label": "one of {valid_labels}",
    "key_concerns": ["list of specific concerns or issues mentioned"],
    "emotional_tone": "brief description of the emotional tone in Japanese"
}}

The label must match the score range:
- very_negative: -1.0 to -0.6
- negative: -0.6 to -0.2
- neutral: -0.2 to 0.2
- positive: 0.2 to 0.6
- very_positive: 0.6 to 1.0
"""

                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]

                response = await self.openai_service.chat_completion_json(
                    messages=messages,
                    temperature=0.0,
                    max_tokens=500
                )

            # バリデーション
            if "overall_score" not in response:
                raise ValueError("Missing 'overall_score' in response")
            if "label" not in response:
                raise ValueError("Missing 'label' in response")

            overall_score = float(response["overall_score"])
            label = response["label"]

            # スコア範囲チェック
            if not (-1.0 <= overall_score <= 1.0):
                overall_score = max(-1.0, min(1.0, overall_score))
                response["overall_score"] = overall_score

            # ラベルの妥当性チェック
            if label not in valid_labels:
                # スコアからラベルを推測
                if overall_score <= -0.6:
                    label = "very_negative"
                elif overall_score <= -0.2:
                    label = "negative"
                elif overall_score <= 0.2:
                    label = "neutral"
                elif overall_score <= 0.6:
                    label = "positive"
                else:
                    label = "very_positive"
                response["label"] = label

            # ラベルとスコアの一貫性チェック
            # 2026-09-01 設計変更：食い違ったら「ラベル（言葉の判断）」を正とし、
            # スコアの方をラベルの区間へ丸める。
            # 旧実装は逆（スコアを正としてラベルを上書き）だったが、正解セット10件との
            # 突き合わせで、食い違った3件すべてラベルの方が人間の判断と一致しており、
            # 上書きがわざわざ精度を壊していた（LLMは言葉の判断が得意で数値の較正は苦手）。
            # 根拠：答え合わせ_第1回.html
            from app.core.quality_config import validate_sentiment_label_score
            if not validate_sentiment_label_score(label, overall_score):
                lo, hi = SENTIMENT_LABEL_RANGES[label]
                clamped = max(lo, min(hi, overall_score))
                self.logger.warning(
                    "Label/score inconsistency; trusting label, clamping score",
                    label=label,
                    score=overall_score,
                    clamped=clamped
                )
                overall_score = clamped
                response["overall_score"] = overall_score

            return {
                "overall_score": overall_score,
                "label": label,
                "key_concerns": response.get("key_concerns", []),
                "emotional_tone": response.get("emotional_tone", "")
            }

        except Exception as e:
            self.logger.error("Sentiment analysis failed", error=str(e))
            # フォールバック
            return {
                "overall_score": 0.0,
                "label": "neutral",
                "key_concerns": [],
                "emotional_tone": "分析できませんでした",
                "fallback": True,  # LLM失敗時のフォールバックであることを機械で判別するための印・No.30
            }

    async def _execute_urgency(
        self, task: Task, prompt: str, feedback: Optional[AgentFeedback] = None
    ) -> Dict[str, Any]:
        """緊急度判定タスク実行（LLM使用、LangChain対応）"""
        from app.core.quality_config import QUALITY_THRESHOLDS

        valid_levels = QUALITY_THRESHOLDS["urgency"]["valid_levels"]
        level_mapping = QUALITY_THRESHOLDS["urgency"]["level_score_mapping"]
        feedback_text = self._feedback_text(feedback)

        # コンテキスト情報を取得（顧客ティアは後で使用）
        customer_tier = "standard"
        if task.context:
            customer_context = task.context.get("customer_context", {})
            if customer_context.get("profile"):
                customer_tier = customer_context["profile"].get("tier", "standard")

        try:
            # LangChainを使用する場合
            if settings.USE_LANGCHAIN and hasattr(self.openai_service, 'langchain_service'):
                # プロンプトテンプレートを作成
                prompt_template = UrgencyPromptTemplate.create()

                # コンテキスト情報をフォーマット（再試行時は前回の指摘を末尾に連結・No.72）
                context_info = UrgencyPromptTemplate.format_context(task.context or {}) + feedback_text

                # LangChainチェーンを実行
                response = await self.openai_service.langchain_service.invoke_chain(
                    prompt_template=prompt_template,
                    input_variables={
                        "ticket_title": task.ticket_title,
                        "ticket_content": task.ticket_content,
                        "context_info": context_info
                    },
                    temperature=0.0,
                    max_tokens=500
                )
            else:
                # 既存の方法（フォールバック）
                context_info = ""
                if task.context:
                    customer_context = task.context.get("customer_context", {})
                    if customer_context.get("profile"):
                        customer_tier = customer_context["profile"].get("tier", "standard")
                        context_info += f"\nCustomer Tier: {customer_tier}\n"

                    billing_context = task.context.get("billing_context", {})
                    if billing_context.get("subscription_status"):
                        context_info += f"Subscription Status: {billing_context['subscription_status']}\n"

                # 抽出型プロンプト（LangChain経路と同じ内容。テンプレの二重波括弧を単数に戻して使う）
                from app.prompts.task_prompts import UrgencyPromptTemplate as _UPT
                _tmpl = _UPT.create()
                system_prompt = _tmpl.messages[0].prompt.template.replace("{{", "{").replace("}}", "}")
                user_prompt = f"""
Assess the following support ticket:

Title: {task.ticket_title}
Content: {task.ticket_content}
{context_info}{feedback_text}
"""

                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]

                response = await self.openai_service.chat_completion_json(
                    messages=messages,
                    temperature=0.0,
                    max_tokens=500
                )

            # 2026-09-01 設計変更：レベルはSLA表で機械的に決定する（緊急度SLA表.html）。
            # LLMの出力は「事実」のみ。旧実装のスコア↔レベル整合補正・ティア加点補正は
            # 二重計上と説明不能の温床だったため、この置き換えで全て廃止。
            from app.core.quality_config import (
                URGENCY_SLA_TABLE, URGENCY_LEVEL_ORDER, URGENCY_LEVEL_SCORES
            )
            impact = str(response.get("impact_level", "L1")).strip().upper()
            if impact not in URGENCY_SLA_TABLE:
                self.logger.warning("Unknown impact_level; defaulting to L1", impact=impact)
                impact = "L1"
            deadline = bool(response.get("explicit_deadline", False))
            data_loss = bool(response.get("data_loss", False))
            dispute = bool(response.get("dispute", False))

            tier = customer_tier if customer_tier in ("standard", "premium", "enterprise") else "standard"
            level = URGENCY_SLA_TABLE[impact][tier]
            idx = URGENCY_LEVEL_ORDER.index(level)
            factors = [f"影響度={impact}", f"ティア={tier}", f"SLA表→{level}"]

            # 修正ルール（設計書記載の順で適用）
            if dispute and idx < URGENCY_LEVEL_ORDER.index("high"):
                idx = URGENCY_LEVEL_ORDER.index("high")
                factors.append("金銭・対応への不服→最低high")
            if deadline and idx < len(URGENCY_LEVEL_ORDER) - 1:
                idx += 1
                factors.append("明示的な期限→1段上げ")
            if data_loss:
                idx = len(URGENCY_LEVEL_ORDER) - 1
                factors.append("データ喪失・不可逆→critical")

            level = URGENCY_LEVEL_ORDER[idx]
            return {
                "score": URGENCY_LEVEL_SCORES[level],
                "level": level,
                "business_impact": response.get("reasoning", "影響を評価できませんでした"),
                "factors": factors
            }

        except Exception as e:
            self.logger.error("Urgency assessment failed", error=str(e))
            # フォールバック: ルールベース判定
            return self._fallback_urgency(task, customer_tier)

    async def _execute_response_generation(
        self, task: Task, prompt: str, feedback: Optional[AgentFeedback] = None
    ) -> Dict[str, Any]:
        """回答案生成（2026-09-06 簡易RAG）。
        収集係が入れた検索結果を番号付きの根拠として渡し、結果に sources を同梱する。
        旧実装の仮ナレッジ（モック知識ベースモジュール）参照と先頭200文字の切り詰めは廃止。"""
        from app.core.quality_config import QUALITY_THRESHOLDS, expected_tone_for

        context = task.context or {}
        evidence_text, sources = build_evidence(context)

        # 期待トーン（No.64）：司令塔から渡された感情ラベルから規則で決め、プロンプトにも評価にも同じ値を使う。
        # 感情が未実行（回答案だけを頼んだとき）は既定の professional
        sentiment_label = ((context.get("analysis_results") or {}).get("sentiment") or {}).get("label")
        expected_tone = expected_tone_for(sentiment_label)
        tone_text = f"\n期待トーン: {expected_tone}（感情={sentiment_label or '未実行'}）\n"

        # 再試行時：前回の指摘（根拠のない具体情報 など）を必ず直す指示として添える
        feedback_text = self._feedback_text(feedback, label="前回の回答案への指摘（必ず直すこと）")

        try:
            if settings.USE_LANGCHAIN and hasattr(self.openai_service, "langchain_service"):
                prompt_template = ResponseGenerationPromptTemplate.create()
                context_info = ResponseGenerationPromptTemplate.format_context(context) + tone_text + feedback_text
                response = await self.openai_service.langchain_service.invoke_chain(
                    prompt_template=prompt_template,
                    input_variables={
                        "ticket_title": task.ticket_title,
                        "ticket_content": task.ticket_content,
                        "context_info": context_info,
                    },
                    temperature=0.3,
                    max_tokens=1500,
                )
            else:
                system_prompt = ResponseGenerationPromptTemplate.create().messages[0].prompt.template.replace("{{", "{").replace("}}", "}")
                user_prompt = f"""以下のサポートチケットに対して、共感的で具体的な回答を生成してください。

チケット:
タイトル: {task.ticket_title}
内容: {task.ticket_content}

{ResponseGenerationPromptTemplate.format_context(context)}{tone_text}{feedback_text}
"""
                response = await self.openai_service.chat_completion_json(
                    messages=[{"role": "system", "content": system_prompt},
                              {"role": "user", "content": user_prompt}],
                    temperature=0.3,
                    max_tokens=1500,
                )

            if "response" not in response:
                raise ValueError("Missing 'response' in response")
            response_text = response["response"]

            min_length = QUALITY_THRESHOLDS["response_generation"]["min_length"]
            max_length = QUALITY_THRESHOLDS["response_generation"]["max_length"]
            if len(response_text) < min_length:
                self.logger.warning("Response too short", length=len(response_text), min_length=min_length)
                response_text += "\n\n追加のサポートが必要な場合は、お気軽にお問い合わせください。"
            if len(response_text) > max_length:
                response_text = response_text[:max_length] + "..."

            return {
                "response": response_text,
                "tone": response.get("tone", "professional"),   # モデルの自己申告（参考値。評価には使わない）
                "expected_tone": expected_tone,                  # 感情ラベルから決めた期待トーン（評価の基準）
                "steps": response.get("steps", []),
                "next_actions": response.get("next_actions", []),
                "estimated_resolution_time": response.get("estimated_resolution_time", "不明"),
                "confidence": float(response.get("confidence", 0.8)),
                "sources": sources,
            }

        except Exception as e:
            self.logger.error("Response generation failed", error=str(e))
            return {
                "response": f"お問い合わせいただき、ありがとうございます。\n\n「{task.ticket_title}」について確認いたします。\n\n詳細を確認の上、改めてご連絡いたします。\n\nご不便をおかけして申し訳ございません。",
                "tone": "professional",
                "expected_tone": expected_tone,
                "steps": ["お問い合わせ内容を確認", "担当者に引き継ぎ", "回答を準備"],
                "next_actions": ["サポートチームからの連絡をお待ちください"],
                "estimated_resolution_time": "1〜2営業日",
                "confidence": 0.5,
                "sources": sources,
                "fallback": True,  # LLM失敗時のフォールバックであることを機械で判別するための印・No.30
            }

    async def _execute_similar_tickets(self, task: Task, prompt: str) -> Dict[str, Any]:
        """類似チケット検索タスク実行"""
        enhanced_prompt = f"""
{prompt}

Find similar tickets. Return a JSON array with objects containing:
- id: int
- ticket_number: string
- title: string
- similarity_score: float (0.0-1.0)
"""

        # コンテキストから類似チケット情報を取得
        similar_tickets = []
        if task.context and task.context.get("similar_tickets"):
            for ticket in task.context["similar_tickets"]:
                similar_tickets.append({
                    "id": ticket.get("id", 0),
                    # 2026-09-06 修正: SimilarTicketInfo.id は既に "T07" 形式の文字列なので
                    # 数値フォーマット（:06d）はせずそのまま使う（以前は int 前提で ValueError になっていた）
                    "ticket_number": str(ticket.get("id", "")),
                    "title": ticket.get("title", ""),
                    "similarity_score": ticket.get("similarity_score", 0.0)
                })

        return {
            "similar_tickets": similar_tickets[:5]  # 最大5件
        }

    async def _execute_comprehensive(self, task: Task, prompt: str) -> Dict[str, Any]:
        """包括的分析タスク実行"""
        # すべての分析タイプを並行実行
        import asyncio

        classification_task = Task(
            id=f"{task.id}_classification",
            type="classification",
            ticket_id=task.ticket_id,
            ticket_title=task.ticket_title,
            ticket_content=task.ticket_content,
            context=task.context
        )

        sentiment_task = Task(
            id=f"{task.id}_sentiment",
            type="sentiment",
            ticket_id=task.ticket_id,
            ticket_title=task.ticket_title,
            ticket_content=task.ticket_content,
            context=task.context
        )

        urgency_task = Task(
            id=f"{task.id}_urgency",
            type="urgency",
            ticket_id=task.ticket_id,
            ticket_title=task.ticket_title,
            ticket_content=task.ticket_content,
            context=task.context
        )

        results = await asyncio.gather(
            self._execute_classification(classification_task, prompt),
            self._execute_sentiment(sentiment_task, prompt),
            self._execute_urgency(urgency_task, prompt),
            return_exceptions=True
        )

        return {
            "classification": results[0] if not isinstance(results[0], Exception) else None,
            "sentiment": results[1] if not isinstance(results[1], Exception) else None,
            "urgency": results[2] if not isinstance(results[2], Exception) else None
        }

    def _fallback_classification(self, task: Task) -> Dict[str, Any]:
        """フォールバック: ルールベース分類。
        返す名前は 2026-09-01 の新6区分（valid_categories）に揃える。
        2026-11-29 まで旧体系（technical_issue・billing_question・feature_request）を返しており、
        評価側の valid_categories に無いため致命注記になっていた（No.74）"""
        content_lower = (task.ticket_title + " " + task.ticket_content).lower()

        if any(keyword in content_lower for keyword in ["ログイン", "login", "認証", "パスワード", "password"]):
            category = "tech_trouble"      # 動かない・原因不明は技術サポートで切り分ける（ルール1）
        elif any(keyword in content_lower for keyword in ["請求", "billing", "支払い", "payment", "invoice"]):
            category = "billing"
        elif any(keyword in content_lower for keyword in ["要望", "request", "追加", "add", "機能", "feature"]):
            category = "feedback"
        else:
            category = "other"

        return {
            "category": category,
            "confidence": 0.6,  # フォールバックは低めの信頼度
            "reasoning": "ルールベース分類（LLM分析失敗時のフォールバック）",
            "fallback": True,  # LLM失敗時のフォールバックであることを機械で判別するための印・No.30
        }

    def _fallback_urgency(self, task: Task, customer_tier: str) -> Dict[str, Any]:
        """フォールバック: ルールベース緊急度判定"""
        urgency_score = 0.5

        # 顧客ティアによる調整
        if customer_tier == "premium":
            urgency_score += 0.2
        elif customer_tier == "enterprise":
            urgency_score += 0.3

        # キーワードベースの調整
        content_lower = (task.ticket_title + " " + task.ticket_content).lower()
        if any(keyword in content_lower for keyword in ["緊急", "urgent", "停止", "down", "使えない", "cannot use"]):
            urgency_score += 0.2

        urgency_score = min(1.0, urgency_score)

        if urgency_score >= 0.8:
            level = "critical"
        elif urgency_score >= 0.6:
            level = "high"
        elif urgency_score >= 0.3:
            level = "medium"
        else:
            level = "low"

        return {
            "score": urgency_score,
            "level": level,
            "business_impact": "ルールベース判定（LLM分析失敗時のフォールバック）",
            "factors": ["customer_tier", "keyword_analysis"],
            "fallback": True,  # LLM失敗時のフォールバックであることを機械で判別するための印・No.30
        }
