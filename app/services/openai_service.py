"""
OpenAI Service - OpenAI API呼び出しの統一インターフェース
JSON mode対応、エラーハンドリング、リトライロジックを含む
"""

import json
import asyncio
from typing import Dict, Any, Optional, List
from openai import OpenAI, APIError, RateLimitError, APIConnectionError
from loguru import logger

from app.core.config import settings
from app.core.quality_config import OPENAI_CONFIG
from app.prompts.evaluation_prompts import (
    ConsistencyEvaluationPromptTemplate,
    ToneEvaluationPromptTemplate,
    UsefulnessEvaluationPromptTemplate
)


class OpenAIService:
    """OpenAI APIサービス（LangChain統合対応）"""

    def __init__(self, use_langchain: Optional[bool] = None) -> None:
        if not settings.OPENAI_API_KEY:
            raise RuntimeError("OPENAI_API_KEY is required")

        self.config = OPENAI_CONFIG
        self.logger = logger

        # LangChain使用の判定
        self.use_langchain = use_langchain if use_langchain is not None else settings.USE_LANGCHAIN

        # フォールバック用に常にOpenAIクライアントを初期化
        self._client = OpenAI(api_key=settings.OPENAI_API_KEY)

        if self.use_langchain:
            try:
                from app.services.langchain_service import LangChainService
                self.langchain_service = LangChainService()
                self.logger.info("Using LangChain for OpenAI calls")
            except ImportError as e:
                self.logger.warning(f"LangChain not available, falling back to OpenAI: {e}")
                self.use_langchain = False

    async def chat_completion(
        self,
        messages: List[Dict[str, str]],
        response_format: Optional[Dict[str, str]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        max_retries: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        OpenAI Chat Completion API呼び出し（リトライ付き、LangChain対応）

        Args:
            messages: メッセージリスト
            response_format: レスポンス形式（{"type": "json_object"}など）
            temperature: 温度パラメータ
            max_tokens: 最大トークン数
            max_retries: 最大リトライ回数

        Returns:
            APIレスポンスの辞書
        """
        # LangChainを使用する場合
        if self.use_langchain and hasattr(self, 'langchain_service'):
            try:
                if response_format and response_format.get("type") == "json_object":
                    return await self.langchain_service.chat_completion_json(
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens
                    )
                else:
                    return await self.langchain_service.chat_completion(
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens
                    )
            except Exception as e:
                self.logger.warning(f"LangChain call failed, falling back to OpenAI: {e}")
                # フォールバック: 通常のOpenAI呼び出しに続行

        # 通常のOpenAI呼び出し（フォールバックまたはLangChain未使用時）
        max_retries = max_retries or self.config["max_retries"]
        temperature = temperature if temperature is not None else self.config["temperature"]
        max_tokens = max_tokens or self.config["max_tokens"]

        for attempt in range(1, max_retries + 1):
            try:
                response = await asyncio.to_thread(
                    self._client.chat.completions.create,
                    model=settings.OPENAI_MODEL,  # .env の OPENAI_MODEL（No.71）
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    timeout=self.config["timeout"]
                )

                content = response.choices[0].message.content

                # JSON modeの場合はパース
                if response_format and response_format.get("type") == "json_object":
                    try:
                        return json.loads(content)
                    except json.JSONDecodeError as e:
                        self.logger.warning("Failed to parse JSON response", error=str(e))
                        # JSONパース失敗時はテキストを返す
                        return {"raw_content": content}

                return {"content": content}

            except RateLimitError as e:
                if attempt < max_retries:
                    wait_time = 2 ** attempt  # 指数バックオフ
                    self.logger.warning(
                        "Rate limit exceeded, retrying",
                        attempt=attempt,
                        wait_time=wait_time
                    )
                    await asyncio.sleep(wait_time)
                    continue
                else:
                    self.logger.error("Rate limit exceeded after max retries")
                    raise

            except APIConnectionError as e:
                if attempt < max_retries:
                    wait_time = 2 ** attempt
                    self.logger.warning(
                        "API connection error, retrying",
                        attempt=attempt,
                        wait_time=wait_time,
                        error=str(e)
                    )
                    await asyncio.sleep(wait_time)
                    continue
                else:
                    self.logger.error("API connection error after max retries", error=str(e))
                    raise

            except APIError as e:
                self.logger.error("OpenAI API error", error=str(e), status_code=getattr(e, "status_code", None))
                raise

            except Exception as e:
                self.logger.error("Unexpected error in OpenAI API call", error=str(e))
                raise

        raise Exception("Max retries exceeded")

    async def chat_completion_json(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        JSON modeでのChat Completion呼び出し（LangChain対応）

        Args:
            messages: メッセージリスト
            temperature: 温度パラメータ
            max_tokens: 最大トークン数

        Returns:
            JSONパース済みのレスポンス
        """
        # LangChainを使用する場合
        if self.use_langchain and hasattr(self, 'langchain_service'):
            try:
                return await self.langchain_service.chat_completion_json(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens
                )
            except Exception as e:
                self.logger.warning(f"LangChain JSON call failed, falling back to OpenAI: {e}")
                # フォールバック: 通常のOpenAI呼び出しに続行

        # 通常のOpenAI呼び出し（フォールバックまたはLangChain未使用時）
        return await self.chat_completion(
            messages=messages,
            response_format={"type": "json_object"},
            temperature=temperature,
            max_tokens=max_tokens
        )

    # 後方互換性のためのメソッド（Phase 2で置き換え予定）
    def classify(self, text: str) -> dict:
        """後方互換性のためのメソッド（非推奨）"""
        self.logger.warning("Using deprecated classify method, use TaskExecutorAgent instead")
        return {"category": "technical_issue", "confidence": 0.85}

    def sentiment(self, text: str) -> dict:
        """後方互換性のためのメソッド（非推奨）"""
        self.logger.warning("Using deprecated sentiment method, use TaskExecutorAgent instead")
        return {"overall_score": 0.2, "label": "neutral"}

    def urgency(self, text: str) -> dict:
        """後方互換性のためのメソッド（非推奨）"""
        self.logger.warning("Using deprecated urgency method, use TaskExecutorAgent instead")
        return {"score": 0.6, "level": "high"}

    def similar_tickets(self, text: str) -> list[dict]:
        """後方互換性のためのメソッド（非推奨）"""
        self.logger.warning("Using deprecated similar_tickets method, use TaskExecutorAgent instead")
        return [
            {"id": 101, "ticket_number": "T-000101", "title": "Login issue", "similarity_score": 0.78}
        ]

    async def evaluate_consistency(
        self,
        field1_name: str,
        field1_value: Any,
        field2_name: str,
        field2_value: Any,
        context: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        LLMによる一貫性評価（LangChain対応）

        Args:
            field1_name: フィールド1の名前
            field1_value: フィールド1の値
            field2_name: フィールド2の名前
            field2_value: フィールド2の値
            context: 追加のコンテキスト情報

        Returns:
            {"consistent": bool, "reasoning": str, "confidence": float}
        """
        # LangChainを使用する場合
        if self.use_langchain and hasattr(self, 'langchain_service'):
            try:
                prompt_template = ConsistencyEvaluationPromptTemplate.create()

                response = await self.langchain_service.invoke_chain(
                    prompt_template=prompt_template,
                    input_variables={
                        "field1_name": field1_name,
                        "field1_value": str(field1_value),
                        "field2_name": field2_name,
                        "field2_value": str(field2_value),
                        "context": context or ""
                    },
                    temperature=0.0
                )
                return response
            except Exception as e:
                self.logger.warning(f"LangChain consistency evaluation failed, falling back: {e}")
                # フォールバック: 既存の方法に続行

        # 既存の方法（フォールバックまたはLangChain未使用時）
        system_prompt = """You are a quality evaluation AI. Evaluate the consistency between two fields.
Return a JSON object with:
- "consistent": boolean (true if the fields are logically consistent)
- "reasoning": string (brief explanation of why they are/aren't consistent)
- "confidence": float (0.0-1.0, confidence in the evaluation)
"""

        context_text = f"\nContext: {context}" if context else ""

        user_prompt = f"""Evaluate consistency between:
{field1_name}: {field1_value}
{field2_name}: {field2_value}
{context_text}

Return JSON format: {{"consistent": true/false, "reasoning": "...", "confidence": 0.0-1.0}}"""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        return await self.chat_completion_json(messages=messages, temperature=0.0)

    async def evaluate_tone(
        self,
        text: str,
        expected_tone: str,
        context: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        LLMによるトーン評価（LangChain対応）

        Args:
            text: 評価対象のテキスト
            expected_tone: 期待されるトーン（empathetic, professional, friendly等）
            context: 追加のコンテキスト情報

        Returns:
            {"appropriate": bool, "detected_tone": str, "reasoning": str, "confidence": float}
        """
        # LangChainを使用する場合
        if self.use_langchain and hasattr(self, 'langchain_service'):
            try:
                prompt_template = ToneEvaluationPromptTemplate.create()

                response = await self.langchain_service.invoke_chain(
                    prompt_template=prompt_template,
                    input_variables={
                        "text": text,
                        "expected_tone": expected_tone,
                        "context": context or ""
                    },
                    temperature=0.0
                )
                return response
            except Exception as e:
                self.logger.warning(f"LangChain tone evaluation failed, falling back: {e}")
                # フォールバック: 既存の方法に続行

        # 既存の方法（フォールバックまたはLangChain未使用時）
        system_prompt = """You are a tone evaluation AI. Evaluate if the text matches the expected tone.
Return a JSON object with:
- "appropriate": boolean (true if tone matches expected)
- "detected_tone": string (the tone you detected)
- "reasoning": string (brief explanation)
- "confidence": float (0.0-1.0, confidence in the evaluation)
"""

        context_text = f"\nContext: {context}" if context else ""

        user_prompt = f"""Evaluate if the following text matches the expected tone "{expected_tone}":
Text: {text}
{context_text}

Return JSON format: {{"appropriate": true/false, "detected_tone": "...", "reasoning": "...", "confidence": 0.0-1.0}}"""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        return await self.chat_completion_json(messages=messages, temperature=0.0)

    async def evaluate_usefulness(
        self,
        original_query: str,
        generated_response: str,
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        LLMによる有用性評価（LangChain対応）

        Args:
            original_query: 元のクエリ/質問
            generated_response: 生成された回答
            context: 追加のコンテキスト（ナレッジベース記事、類似チケット等）

        Returns:
            {"useful": bool, "helpfulness_score": float, "reasoning": str, "missing_elements": List[str], "confidence": float}
        """
        # LangChainを使用する場合
        if self.use_langchain and hasattr(self, 'langchain_service'):
            try:
                prompt_template = UsefulnessEvaluationPromptTemplate.create()

                # コンテキスト情報をフォーマット
                context_info = UsefulnessEvaluationPromptTemplate.format_context(context or {})

                response = await self.langchain_service.invoke_chain(
                    prompt_template=prompt_template,
                    input_variables={
                        "original_query": original_query,
                        "generated_response": generated_response,
                        "context_info": context_info
                    },
                    temperature=0.0
                )
                return response
            except Exception as e:
                self.logger.warning(f"LangChain usefulness evaluation failed, falling back: {e}")
                # フォールバック: 既存の方法に続行

        # 既存の方法（フォールバックまたはLangChain未使用時）
        system_prompt = """You are a usefulness evaluation AI. Evaluate if a generated response is useful for answering the original query.
Return a JSON object with:
- "useful": boolean (true if the response is useful)
- "helpfulness_score": float (0.0-1.0, how helpful the response is)
- "reasoning": string (brief explanation)
- "missing_elements": array of strings (what important information might be missing)
- "confidence": float (0.0-1.0, confidence in the evaluation)
"""

        context_text = ""
        if context:
            if "knowledge_articles" in context:
                context_text += f"\nRelevant Knowledge Articles: {len(context['knowledge_articles'])} articles"
            if "similar_tickets" in context:
                context_text += f"\nSimilar Tickets: {len(context['similar_tickets'])} tickets"

        user_prompt = f"""Evaluate if the following response is useful for answering the query:
Query: {original_query}
Response: {generated_response}
{context_text}

Return JSON format: {{"useful": true/false, "helpfulness_score": 0.0-1.0, "reasoning": "...", "missing_elements": [...], "confidence": 0.0-1.0}}"""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        return await self.chat_completion_json(messages=messages, temperature=0.0)
