"""
Quality Evaluator Agent - 品質評価AIエージェント
タスク実行結果を評価し、問題があればフィードバックを生成する
"""

import time
from typing import List, Optional

from loguru import logger

from app.core.verdict import decide_verdict
from app.models.agent_schemas import AgentFeedback, Evaluation, Issue, QualityCriteria, TaskResult
from app.services.openai_service import OpenAIService


class QualityEvaluatorAgent:
    """品質評価AIエージェント"""

    def __init__(self, openai_service: Optional[OpenAIService] = None):
        self.openai_service = openai_service
        self.logger = logger

    async def evaluate_result(
        self, task_result: TaskResult, criteria: QualityCriteria, original_task_type: str, retry_count: int = 0
    ) -> Evaluation:
        """
        タスク実行結果を評価

        Args:
            task_result: 評価対象のタスク実行結果
            criteria: 品質評価基準
            original_task_type: 元のタスクタイプ
            retry_count: これまでの再試行回数（合否判定の再試行可否に使う）

        Returns:
            Evaluation: 評価結果
        """
        start_time = time.time()
        task_id = task_result.task_id

        self.logger.info("Quality evaluator started", task_id=task_id)

        try:
            # 基本的なチェック
            # 実行失敗・結果なしも新形式で返す（verdict既定値"ok"のまま返すと
            # 「失敗した結果をそのまま渡せる」ことになり矛盾するため）2026-09-03 レビュー修正
            if not task_result.success:
                issue = Issue(message="Task execution failed", severity="critical", fixable=False)
                return Evaluation(
                    verdict="ok_with_notes",
                    critical_issues=[issue],
                    passed=False,
                    score=None,
                    issues=[issue.message],
                    feedback="The task execution failed. Please retry with improved error handling.",
                )

            if not task_result.result:
                issue = Issue(message="No result data", severity="critical", fixable=False)
                return Evaluation(
                    verdict="ok_with_notes",
                    critical_issues=[issue],
                    passed=False,
                    score=None,
                    issues=[issue.message],
                    feedback="The task execution did not return any result data.",
                )

            # タスクタイプに応じた評価
            if original_task_type == "classification":
                evaluation = await self._evaluate_classification(task_result, criteria, retry_count)
            elif original_task_type == "sentiment":
                evaluation = await self._evaluate_sentiment(task_result, criteria, retry_count)
            elif original_task_type == "urgency":
                evaluation = await self._evaluate_urgency(task_result, criteria, retry_count)
            elif original_task_type == "similar_tickets":
                evaluation = await self._evaluate_similar_tickets(task_result, criteria, retry_count)
            elif original_task_type == "response_generation":
                evaluation = await self._evaluate_response_generation(task_result, criteria, retry_count)
            elif original_task_type == "comprehensive":
                evaluation = await self._evaluate_comprehensive(task_result, criteria, retry_count)
            else:
                evaluation = await self._evaluate_generic(task_result, criteria, retry_count)

            # フィードバック生成
            feedback = self._generate_feedback(task_result, evaluation, original_task_type)
            evaluation.feedback = feedback

            evaluation_time_ms = int((time.time() - start_time) * 1000)

            self.logger.info(
                "Quality evaluator completed",
                task_id=task_id,
                passed=evaluation.passed,
                score=evaluation.score,
                evaluation_time_ms=evaluation_time_ms,
            )

            return evaluation

        except Exception as e:
            self.logger.error("Quality evaluator failed", task_id=task_id, error=str(e))

            issue = Issue(message=f"Evaluation error: {str(e)}", severity="critical", fixable=False)
            return Evaluation(
                verdict="ok_with_notes",
                critical_issues=[issue],
                passed=False,
                score=None,
                issues=[issue.message],
                feedback="An error occurred during quality evaluation.",
            )

    async def _evaluate_classification(
        self, task_result: TaskResult, criteria: QualityCriteria, retry_count: int = 0
    ) -> Evaluation:
        """分類結果の評価"""
        from app.core.quality_config import QUALITY_THRESHOLDS

        result = task_result.result
        critical: List[Issue] = []
        minor: List[Issue] = []

        # 必須フィールドチェック
        if "category" not in result:
            critical.append(Issue(message="Missing 'category' field", severity="critical", fixable=True))

        if "confidence" not in result:
            critical.append(Issue(message="Missing 'confidence' field", severity="critical", fixable=True))

        # 有効なカテゴリ値かチェック（一覧に無い値）
        category = result.get("category")
        valid_categories = QUALITY_THRESHOLDS["classification"]["valid_categories"]
        if category is not None and category not in valid_categories:
            critical.append(Issue(message=f"Invalid category: {category}", severity="critical", fixable=True))

        # 信頼度チェック
        confidence = result.get("confidence", 0.0)
        if confidence < criteria.min_confidence:
            minor.append(
                Issue(message=f"Confidence too low: {confidence} < {criteria.min_confidence}", severity="minor")
            )

        # 推論の有無チェック
        if criteria.require_reasoning and "reasoning" not in result:
            critical.append(Issue(message="Missing 'reasoning' field (required)", severity="critical", fixable=True))

        # 一貫性チェック（LLM評価）
        if criteria.check_consistency:
            reasoning = result.get("reasoning", "")
            if category and reasoning:
                if self.openai_service is not None:
                    # LLMによる一貫性評価
                    try:
                        consistency_eval = await self.openai_service.evaluate_consistency(
                            field1_name="category",
                            field1_value=category,
                            field2_name="reasoning",
                            field2_value=reasoning,
                            context=f"Classification task: category={category}, reasoning={reasoning}",
                        )

                        if not consistency_eval.get("consistent", True):
                            critical.append(
                                Issue(
                                    message=f"Category and reasoning are inconsistent: {consistency_eval.get('reasoning', 'No explanation')}",
                                    severity="critical",
                                    fixable=False,
                                )
                            )
                        elif consistency_eval.get("confidence", 1.0) < 0.7:
                            minor.append(Issue(message="Low confidence in consistency evaluation", severity="minor"))
                    except Exception as e:
                        self.logger.warning("LLM consistency check failed", error=str(e))
                        minor.append(
                            Issue(message="Consistency check skipped (LLM evaluation unavailable)", severity="minor")
                        )
                else:
                    # openai_serviceが無い経路（構造チェックのみ）はLLM評価をスキップする
                    minor.append(
                        Issue(message="Consistency check skipped (LLM evaluation unavailable)", severity="minor")
                    )

        # 完全性チェック
        if criteria.check_completeness:
            required_fields = ["category", "confidence"]
            for field in required_fields:
                if field not in result or result[field] is None:
                    critical.append(
                        Issue(message=f"Missing or null value for '{field}'", severity="critical", fixable=True)
                    )

        verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
        return Evaluation(
            verdict=verdict,
            critical_issues=critical,
            minor_issues=minor,
            retryable=retryable,
            passed=(verdict == "ok"),
            score=None,
            issues=[i.message for i in critical + minor],
        )

    async def _evaluate_sentiment(
        self, task_result: TaskResult, criteria: QualityCriteria, retry_count: int = 0
    ) -> Evaluation:
        """感情分析結果の評価"""
        result = task_result.result
        critical: List[Issue] = []
        minor: List[Issue] = []

        # 必須フィールドチェック
        if "overall_score" not in result:
            critical.append(Issue(message="Missing 'overall_score' field", severity="critical", fixable=True))

        if "label" not in result:
            critical.append(Issue(message="Missing 'label' field", severity="critical", fixable=True))

        # スコア範囲チェック
        overall_score = result.get("overall_score", 0.0)
        if not (-1.0 <= overall_score <= 1.0):
            critical.append(
                Issue(
                    message=f"Invalid overall_score range: {overall_score} (should be -1.0 to 1.0)",
                    severity="critical",
                    fixable=True,
                )
            )

        # ラベルとスコアの一貫性チェック（規則で判定。LLM の採点には掛けない）
        # 2026-11-29 No.75：以前は LLM（evaluate_consistency）に採点させていたが、採点モデルが
        # gpt-4o-mini になると「neutral と 0.0 は不整合」という致命注記を付けた。neutral の 0.0 は
        # 定義（SENTIMENT_LABEL_RANGES）どおりの値で、文は正しい。区間の内外は規則で決まる事柄なので
        # LLM に聞かない。区間外は「無効値」と同じ致命×修正可能（再試行で直る見込み）とする
        if criteria.check_consistency:
            label = result.get("label", "")
            if label and overall_score is not None:
                if not self._check_sentiment_label_score_consistency(label, overall_score):
                    critical.append(
                        Issue(
                            message=f"Label and score are inconsistent: label={label}, score={overall_score} is outside the label's range",
                            severity="critical",
                            fixable=True,
                        )
                    )

        verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
        return Evaluation(
            verdict=verdict,
            critical_issues=critical,
            minor_issues=minor,
            retryable=retryable,
            passed=(verdict == "ok"),
            score=None,
            issues=[i.message for i in critical + minor],
        )

    async def _evaluate_urgency(
        self, task_result: TaskResult, criteria: QualityCriteria, retry_count: int = 0
    ) -> Evaluation:
        """緊急度判定結果の評価"""
        result = task_result.result
        critical: List[Issue] = []
        minor: List[Issue] = []

        # 必須フィールドチェック
        if "score" not in result:
            critical.append(Issue(message="Missing 'score' field", severity="critical", fixable=True))

        if "level" not in result:
            critical.append(Issue(message="Missing 'level' field", severity="critical", fixable=True))

        # スコア範囲チェック
        urgency_score = result.get("score", 0.0)
        if not (0.0 <= urgency_score <= 1.0):
            critical.append(
                Issue(
                    message=f"Invalid urgency score range: {urgency_score} (should be 0.0 to 1.0)",
                    severity="critical",
                    fixable=True,
                )
            )

        # レベルとスコアの一貫性チェック（LLM評価）
        if criteria.check_consistency:
            level = result.get("level", "")
            if level and urgency_score is not None:
                # LLMによる一貫性評価
                try:
                    consistency_eval = await self.openai_service.evaluate_consistency(
                        field1_name="urgency_level",
                        field1_value=level,
                        field2_name="urgency_score",
                        field2_value=urgency_score,
                        context=f"Urgency assessment: level={level}, score={urgency_score} (expected range: 0.0 to 1.0)",
                    )

                    if not consistency_eval.get("consistent", True):
                        critical.append(
                            Issue(
                                message=f"Level and score are inconsistent: {consistency_eval.get('reasoning', 'No explanation')}",
                                severity="critical",
                                fixable=False,
                            )
                        )
                    elif consistency_eval.get("confidence", 1.0) < 0.7:
                        minor.append(Issue(message="Low confidence in consistency evaluation", severity="minor"))
                except Exception as e:
                    self.logger.warning("LLM consistency check failed, using fallback", error=str(e))
                    # フォールバック: 範囲チェック
                    if not self._check_urgency_level_score_consistency(level, urgency_score):
                        minor.append(
                            Issue(message="Level and score are inconsistent (fallback check)", severity="minor")
                        )

        verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
        return Evaluation(
            verdict=verdict,
            critical_issues=critical,
            minor_issues=minor,
            retryable=retryable,
            passed=(verdict == "ok"),
            score=None,
            issues=[i.message for i in critical + minor],
        )

    async def _evaluate_similar_tickets(
        self, task_result: TaskResult, criteria: QualityCriteria, retry_count: int = 0
    ) -> Evaluation:
        """類似チケット検索結果の評価"""
        result = task_result.result
        critical: List[Issue] = []
        minor: List[Issue] = []

        # 必須フィールドチェック
        if "similar_tickets" not in result:
            critical.append(Issue(message="Missing 'similar_tickets' field", severity="critical", fixable=True))
            verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
            return Evaluation(
                verdict=verdict,
                critical_issues=critical,
                minor_issues=minor,
                retryable=retryable,
                passed=(verdict == "ok"),
                score=None,
                issues=[i.message for i in critical + minor],
            )

        similar_tickets = result.get("similar_tickets", [])

        # 完全性チェック
        if criteria.check_completeness:
            for i, ticket in enumerate(similar_tickets):
                if "id" not in ticket:
                    critical.append(Issue(message=f"Ticket {i}: Missing 'id' field", severity="critical", fixable=True))
                if "similarity_score" not in ticket:
                    critical.append(
                        Issue(
                            message=f"Ticket {i}: Missing 'similarity_score' field", severity="critical", fixable=True
                        )
                    )
                else:
                    sim_score = ticket.get("similarity_score", 0.0)
                    if not (0.0 <= sim_score <= 1.0):
                        critical.append(
                            Issue(
                                message=f"Ticket {i}: Invalid similarity_score range", severity="critical", fixable=True
                            )
                        )

        verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
        return Evaluation(
            verdict=verdict,
            critical_issues=critical,
            minor_issues=minor,
            retryable=retryable,
            passed=(verdict == "ok"),
            score=None,
            issues=[i.message for i in critical + minor],
        )

    async def _evaluate_comprehensive(
        self, task_result: TaskResult, criteria: QualityCriteria, retry_count: int = 0
    ) -> Evaluation:
        """包括的分析結果の評価"""
        result = task_result.result
        critical: List[Issue] = []
        minor: List[Issue] = []

        # 各分析タイプの結果を評価
        if "classification" in result:
            classification_result = TaskResult(
                task_id=f"{task_result.task_id}_classification", success=True, result=result["classification"]
            )
            classification_eval = await self._evaluate_classification(classification_result, criteria, retry_count)
            if not classification_eval.passed:
                critical.append(
                    Issue(
                        message=f"Classification: {', '.join(classification_eval.issues)}",
                        severity="critical",
                        fixable=any(i.fixable for i in classification_eval.critical_issues),
                    )
                )

        if "sentiment" in result:
            sentiment_result = TaskResult(
                task_id=f"{task_result.task_id}_sentiment", success=True, result=result["sentiment"]
            )
            sentiment_eval = await self._evaluate_sentiment(sentiment_result, criteria, retry_count)
            if not sentiment_eval.passed:
                critical.append(
                    Issue(
                        message=f"Sentiment: {', '.join(sentiment_eval.issues)}",
                        severity="critical",
                        fixable=any(i.fixable for i in sentiment_eval.critical_issues),
                    )
                )

        if "urgency" in result:
            urgency_result = TaskResult(
                task_id=f"{task_result.task_id}_urgency", success=True, result=result["urgency"]
            )
            urgency_eval = await self._evaluate_urgency(urgency_result, criteria, retry_count)
            if not urgency_eval.passed:
                critical.append(
                    Issue(
                        message=f"Urgency: {', '.join(urgency_eval.issues)}",
                        severity="critical",
                        fixable=any(i.fixable for i in urgency_eval.critical_issues),
                    )
                )

        verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
        return Evaluation(
            verdict=verdict,
            critical_issues=critical,
            minor_issues=minor,
            retryable=retryable,
            passed=(verdict == "ok"),
            score=None,
            issues=[i.message for i in critical + minor],
        )

    async def _evaluate_generic(
        self, task_result: TaskResult, criteria: QualityCriteria, retry_count: int = 0
    ) -> Evaluation:
        """汎用的な評価"""
        result = task_result.result
        critical: List[Issue] = []
        minor: List[Issue] = []

        if not result:
            critical.append(Issue(message="Empty result", severity="critical", fixable=True))

        if criteria.check_completeness and isinstance(result, dict):
            if len(result) == 0:
                critical.append(Issue(message="Result is empty dictionary", severity="critical", fixable=True))

        verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
        return Evaluation(
            verdict=verdict,
            critical_issues=critical,
            minor_issues=minor,
            retryable=retryable,
            passed=(verdict == "ok"),
            score=None,
            issues=[i.message for i in critical + minor],
        )

    def _check_sentiment_label_score_consistency(self, label: str, score: float) -> bool:
        """感情ラベルとスコアの一貫性チェック"""
        label_ranges = {
            "very_negative": (-1.0, -0.6),
            "negative": (-0.6, -0.2),
            "neutral": (-0.2, 0.2),
            "positive": (0.2, 0.6),
            "very_positive": (0.6, 1.0),
        }

        if label not in label_ranges:
            return False

        min_score, max_score = label_ranges[label]
        return min_score <= score <= max_score

    def _check_urgency_level_score_consistency(self, level: str, score: float) -> bool:
        """緊急度レベルとスコアの一貫性チェック"""
        level_ranges = {"low": (0.0, 0.3), "medium": (0.3, 0.6), "high": (0.6, 0.8), "critical": (0.8, 1.0)}

        if level not in level_ranges:
            return False

        min_score, max_score = level_ranges[level]
        return min_score <= score <= max_score

    async def _evaluate_response_generation(
        self, task_result: TaskResult, criteria: QualityCriteria, retry_count: int = 0
    ) -> Evaluation:
        """回答案生成結果の評価"""
        from app.core.quality_config import QUALITY_THRESHOLDS

        result = task_result.result
        critical: List[Issue] = []
        minor: List[Issue] = []

        # 必須フィールドチェック
        if "response" not in result:
            critical.append(Issue(message="Missing 'response' field", severity="critical", fixable=True))
            verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
            return Evaluation(
                verdict=verdict,
                critical_issues=critical,
                minor_issues=minor,
                retryable=retryable,
                passed=(verdict == "ok"),
                score=None,
                issues=[i.message for i in critical + minor],
            )

        response_text = result.get("response", "")

        # 長さチェック
        thresholds = QUALITY_THRESHOLDS["response_generation"]
        min_length = thresholds["min_length"]
        max_length = thresholds["max_length"]

        if len(response_text) < min_length:
            minor.append(Issue(message=f"Response too short: {len(response_text)} < {min_length}", severity="minor"))

        if len(response_text) > max_length:
            minor.append(Issue(message=f"Response too long: {len(response_text)} > {max_length}", severity="minor"))

        # ステップの有無チェック（No.65：分類が how_to・tech_trouble のときだけ必須）
        # 分類の結果は司令塔が metadata["analysis_results"] に渡す。未実行なら必須にしない
        category = (((task_result.metadata or {}).get("analysis_results") or {}).get("classification") or {}).get(
            "category"
        )
        if category in thresholds["steps_required_categories"]:
            steps = result.get("steps", [])
            if not steps or len(steps) == 0:
                critical.append(
                    Issue(
                        message=f"Missing 'steps' field (required for category={category})",
                        severity="critical",
                        fixable=True,
                    )
                )

        # 根拠のない具体情報（2026-09-06 簡易RAG・No.59）
        # 渡した根拠（sources.text）と顧客の問合せ文のどこにも無い電話番号・URL・金額・絶対日付は
        # ハルシネーションの疑いとして致命・修正可能にする（再試行1回で直る見込みがあるため fixable）
        from app.core.grounding import find_ungrounded_specifics

        sources = result.get("sources") or []
        grounding_text = "\n".join(str(s.get("text", "")) for s in sources)
        grounding_text += "\n" + str((task_result.metadata or {}).get("ticket_content", ""))
        # 2026-09-06 修正(M6): steps だけでなく next_actions にも未根拠の具体情報（URL等）が
        # 紛れ込みうるため、照合対象のテキストに含める
        checked_text = (
            response_text
            + "\n"
            + "\n".join(str(s) for s in (result.get("steps") or []))
            + "\n"
            + "\n".join(str(s) for s in (result.get("next_actions") or []))
        )
        ungrounded = find_ungrounded_specifics(checked_text, grounding_text)
        if ungrounded:
            critical.append(
                Issue(
                    message="根拠のない具体情報: " + "、".join(ungrounded),
                    severity="critical",
                    fixable=True,
                )
            )

        # トーンチェック（LLM評価）
        # 2026-12-02 No.64：期待トーンはモデルの自己申告（result["tone"]）ではなく、司令塔が渡した
        # 感情ラベルから規則（expected_tone_for）で決める。自己申告を基準にすると「文は正しいのに
        # 申告と検出が食い違う」だけで致命注記になっていた（2026-09-06 実測 12件中9件）。
        # 不一致は致命ではなく軽微にする（合否に影響しない。担当者への参考情報）
        if thresholds["tone_check"]:
            from app.core.quality_config import DEFAULT_EXPECTED_TONE, expected_tone_for

            analysis_results = (task_result.metadata or {}).get("analysis_results") or {}
            sentiment_label = (analysis_results.get("sentiment") or {}).get("label")
            expected_tone = expected_tone_for(sentiment_label)
            if not sentiment_label:
                minor.append(
                    Issue(
                        message=f"期待トーンの根拠なし: 感情が未実行のため既定の {DEFAULT_EXPECTED_TONE} で評価",
                        severity="minor",
                    )
                )
            response_text = result.get("response", "")

            if response_text:
                try:
                    tone_eval = await self.openai_service.evaluate_tone(
                        text=response_text,
                        expected_tone=expected_tone,
                        context=f"Customer support response. Expected tone: {expected_tone} (decided from sentiment={sentiment_label or 'unknown'})",
                    )

                    if not tone_eval.get("appropriate", True):
                        detected_tone = tone_eval.get("detected_tone", "unknown")
                        reasoning = tone_eval.get("reasoning", "No explanation")
                        minor.append(
                            Issue(
                                message=f"Tone mismatch: expected '{expected_tone}' (from sentiment={sentiment_label or 'unknown'}), detected '{detected_tone}'. {reasoning}",
                                severity="minor",
                            )
                        )
                    elif tone_eval.get("confidence", 1.0) < 0.7:
                        minor.append(Issue(message="Low confidence in tone evaluation", severity="minor"))
                except Exception as e:
                    self.logger.warning("LLM tone check failed, skipping", error=str(e))
            else:
                minor.append(Issue(message="Missing 'response' field for tone evaluation", severity="minor"))

        # 信頼度チェック
        confidence = result.get("confidence", 0.0)
        min_confidence = thresholds.get("min_confidence", 0.7)
        if confidence < min_confidence:
            minor.append(Issue(message=f"Confidence too low: {confidence} < {min_confidence}", severity="minor"))

        # 有用性チェック（LLM評価）
        try:
            # 元のチケット情報を取得（metadataまたはresultから）
            original_query = ""
            if task_result.metadata and "ticket_content" in task_result.metadata:
                original_query = task_result.metadata["ticket_content"]
            elif "ticket_content" in result:
                original_query = result["ticket_content"]
            else:
                # フォールバック: resultから推測
                original_query = result.get("original_ticket", "")

            if original_query and response_text:
                # コンテキスト情報を構築
                context = {}
                if "source_articles" in result:
                    context["knowledge_articles"] = result["source_articles"]
                if "similar_tickets" in result:
                    context["similar_tickets"] = result["similar_tickets"]

                usefulness_eval = await self.openai_service.evaluate_usefulness(
                    original_query=original_query,
                    generated_response=response_text,
                    context=context if context else None,
                )

                helpfulness_score = usefulness_eval.get("helpfulness_score", 0.0)
                min_helpfulness = thresholds.get("min_helpfulness_score", 0.7)

                if not usefulness_eval.get("useful", True) or helpfulness_score < min_helpfulness:
                    reasoning = usefulness_eval.get("reasoning", "No explanation")
                    missing_elements = usefulness_eval.get("missing_elements", [])

                    issue_msg = (
                        f"Response usefulness is low (score: {helpfulness_score:.2f} < {min_helpfulness}). {reasoning}"
                    )
                    if missing_elements:
                        issue_msg += f" Missing elements: {', '.join(missing_elements)}"

                    minor.append(Issue(message=issue_msg, severity="minor"))
                elif usefulness_eval.get("confidence", 1.0) < 0.7:
                    minor.append(Issue(message="Low confidence in usefulness evaluation", severity="minor"))

                # 不足している要素があれば提案に追加
                missing_elements = usefulness_eval.get("missing_elements", [])
                if missing_elements:
                    for element in missing_elements:
                        minor.append(Issue(message=f"Consider adding: {element}", severity="minor"))
        except Exception as e:
            self.logger.warning("LLM usefulness check failed", error=str(e))
            # フォールバック: 信頼度のみチェック（既に上で実施済み）

        verdict, retryable = decide_verdict(critical, minor, retry_count=retry_count)
        return Evaluation(
            verdict=verdict,
            critical_issues=critical,
            minor_issues=minor,
            retryable=retryable,
            passed=(verdict == "ok"),
            score=None,
            issues=[i.message for i in critical + minor],
        )

    def _generate_suggestions(self, issues: List[str], task_type: str) -> List[str]:
        """改善提案の生成"""
        suggestions = []

        for issue in issues:
            if "Missing" in issue:
                field = issue.split("'")[1] if "'" in issue else "field"
                suggestions.append(f"Ensure '{field}' is included in the result")

            if "too low" in issue.lower():
                suggestions.append("Improve the confidence score by providing more detailed analysis")

            if "inconsistent" in issue.lower():
                suggestions.append("Review the consistency between related fields")

            if "range" in issue.lower():
                suggestions.append("Ensure numeric values are within the expected range")

            if "too short" in issue.lower() and task_type == "response_generation":
                suggestions.append("Provide more detailed response with specific steps and explanations")

            if "too long" in issue.lower() and task_type == "response_generation":
                suggestions.append("Condense the response while maintaining key information")

        return suggestions

    def _generate_feedback(self, task_result: TaskResult, evaluation: Evaluation, task_type: str) -> str:
        """フィードバックメッセージの生成"""
        if evaluation.passed:
            return f"Quality evaluation passed for {task_type}. The result meets all quality criteria."

        feedback_parts = [f"Quality evaluation for {task_type} found {len(evaluation.issues)} issue(s):"]

        for issue in evaluation.issues:
            feedback_parts.append(f"- {issue}")

        if evaluation.suggestions:
            feedback_parts.append("\nSuggestions:")
            for suggestion in evaluation.suggestions:
                feedback_parts.append(f"- {suggestion}")

        return "\n".join(feedback_parts)

    def create_feedback(
        self, task_result: TaskResult, evaluation: Evaluation, original_task_type: str
    ) -> AgentFeedback:
        """エージェント間フィードバックの作成"""
        return AgentFeedback(
            from_agent="quality_evaluator",
            to_agent="task_executor",
            task_id=task_result.task_id,
            passed=evaluation.passed,
            feedback_message=evaluation.feedback or "No feedback provided",
            specific_issues=evaluation.issues,
            suggested_improvements=evaluation.suggestions,
        )
