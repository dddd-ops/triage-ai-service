"""
LangChain Service - LangChain統合サービス
既存のOpenAIServiceを段階的にLangChainに移行
"""

import json
from typing import Dict, Any, Optional, List
from loguru import logger

from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage, BaseMessage
from langchain_core.output_parsers import JsonOutputParser, StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables import RunnablePassthrough

from app.core.config import settings
from app.core.quality_config import OPENAI_CONFIG


class LangChainService:
    """LangChain統合サービス"""

    def __init__(self) -> None:
        if not settings.OPENAI_API_KEY:
            raise RuntimeError("OPENAI_API_KEY is required")

        self.logger = logger
        self.config = OPENAI_CONFIG

        # LangChainトレーシングの設定（V2を使用、または無効化）
        # 古いV1トレーサーを無効化するため、明示的にV2を設定
        import os
        # LANGCHAIN_TRACING_V2が設定されていない場合、falseに設定
        langchain_tracing_v2_raw = os.getenv("LANGCHAIN_TRACING_V2", "false")
        langchain_tracing_v2 = langchain_tracing_v2_raw.strip().split("#")[0].strip().lower() if langchain_tracing_v2_raw else "false"
        if not langchain_tracing_v2 or langchain_tracing_v2 == "":
            os.environ["LANGCHAIN_TRACING_V2"] = "false"
        else:
            os.environ["LANGCHAIN_TRACING_V2"] = langchain_tracing_v2

        # 古いLANGCHAIN_TRACING環境変数をクリーンアップ（V1トレーサーの検出を防ぐ）
        # コメントを除去した値を設定し、V2がfalseの場合は削除
        langchain_tracing_raw = os.getenv("LANGCHAIN_TRACING", "false")
        langchain_tracing_clean = langchain_tracing_raw.strip().split("#")[0].strip().lower() if langchain_tracing_raw else "false"
        # V2がfalseの場合、古い環境変数を削除してV1トレーサーの検出を防ぐ
        if langchain_tracing_v2 == "false":
            if "LANGCHAIN_TRACING" in os.environ:
                os.environ.pop("LANGCHAIN_TRACING", None)
        else:
            # V2が有効な場合のみ、クリーンな値を設定
            if langchain_tracing_clean != langchain_tracing_raw:
                os.environ["LANGCHAIN_TRACING"] = langchain_tracing_clean

        # ChatOpenAIインスタンスの作成
        self.llm = ChatOpenAI(
            model=self.config["model"],
            temperature=self.config["temperature"],
            max_tokens=self.config["max_tokens"],
            api_key=settings.OPENAI_API_KEY,
            timeout=self.config["timeout"],
            max_retries=self.config["max_retries"]
        )

        # JSON出力パーサー
        self.json_parser = JsonOutputParser()
        self.str_parser = StrOutputParser()

    async def chat_completion_json(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        LangChainを使用したJSON modeでのChat Completion

        Args:
            messages: メッセージリスト
            temperature: 温度パラメータ
            max_tokens: 最大トークン数

        Returns:
            JSONパース済みのレスポンス
        """
        try:
            # メッセージをLangChain形式に変換
            langchain_messages = []
            for msg in messages:
                role = msg.get("role", "user")
                content = msg.get("content", "")

                if role == "system":
                    langchain_messages.append(SystemMessage(content=content))
                elif role == "user":
                    langchain_messages.append(HumanMessage(content=content))
                elif role == "assistant":
                    from langchain_core.messages import AIMessage
                    langchain_messages.append(AIMessage(content=content))

            # 一時的なLLMインスタンス（パラメータが指定された場合）
            llm = self.llm
            if temperature is not None or max_tokens is not None:
                llm = ChatOpenAI(
                    model=self.config["model"],
                    temperature=temperature if temperature is not None else self.config["temperature"],
                    max_tokens=max_tokens if max_tokens is not None else self.config["max_tokens"],
                    api_key=settings.OPENAI_API_KEY,
                    timeout=self.config["timeout"],
                    max_retries=self.config["max_retries"]
                )

            # JSON出力を強制するためのプロンプト調整
            # LangChainのJSON modeは、プロンプトにJSON形式を指定することで実現
            if langchain_messages and isinstance(langchain_messages[-1], HumanMessage):
                last_message = langchain_messages[-1].content
                # JSON形式の指定がない場合、追加
                if "JSON" not in last_message.upper() and "json" not in last_message.lower():
                    # システムメッセージにJSON形式の指示を追加
                    json_instruction = SystemMessage(
                        content="You must respond with valid JSON only. Do not include any text before or after the JSON."
                    )
                    langchain_messages.insert(-1, json_instruction)

            # チェーンを構築: LLM -> JSON Parser
            chain = llm | self.json_parser

            # 実行
            result = await chain.ainvoke(langchain_messages)

            return result

        except Exception as e:
            self.logger.error("LangChain chat completion failed", error=str(e))
            raise

    async def chat_completion(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        LangChainを使用した通常のChat Completion

        Args:
            messages: メッセージリスト
            temperature: 温度パラメータ
            max_tokens: 最大トークン数

        Returns:
            レスポンスの辞書
        """
        try:
            # メッセージをLangChain形式に変換
            langchain_messages = []
            for msg in messages:
                role = msg.get("role", "user")
                content = msg.get("content", "")

                if role == "system":
                    langchain_messages.append(SystemMessage(content=content))
                elif role == "user":
                    langchain_messages.append(HumanMessage(content=content))
                elif role == "assistant":
                    from langchain_core.messages import AIMessage
                    langchain_messages.append(AIMessage(content=content))

            # 一時的なLLMインスタンス（パラメータが指定された場合）
            llm = self.llm
            if temperature is not None or max_tokens is not None:
                llm = ChatOpenAI(
                    model=self.config["model"],
                    temperature=temperature if temperature is not None else self.config["temperature"],
                    max_tokens=max_tokens if max_tokens is not None else self.config["max_tokens"],
                    api_key=settings.OPENAI_API_KEY,
                    timeout=self.config["timeout"],
                    max_retries=self.config["max_retries"]
                )

            # チェーンを構築: LLM -> String Parser
            chain = llm | self.str_parser

            # 実行
            result = await chain.ainvoke(langchain_messages)

            return {"content": result}

        except Exception as e:
            self.logger.error("LangChain chat completion failed", error=str(e))
            raise

    def create_prompt_template(
        self,
        system_template: str,
        human_template: str
    ) -> ChatPromptTemplate:
        """
        プロンプトテンプレートの作成

        Args:
            system_template: システムプロンプトテンプレート
            human_template: ユーザープロンプトテンプレート

        Returns:
            ChatPromptTemplate
        """
        return ChatPromptTemplate.from_messages([
            ("system", system_template),
            ("human", human_template)
        ])

    def create_chain(
        self,
        prompt_template: ChatPromptTemplate,
        output_parser: Optional[Any] = None
    ) -> Any:
        """
        チェーンの作成

        Args:
            prompt_template: プロンプトテンプレート
            output_parser: 出力パーサー（Noneの場合は文字列を返す）

        Returns:
            Runnableチェーン
        """
        if output_parser is None:
            output_parser = self.str_parser

        chain = prompt_template | self.llm | output_parser
        return chain

    async def invoke_chain(
        self,
        prompt_template: ChatPromptTemplate,
        input_variables: Dict[str, Any],
        output_parser: Optional[Any] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        プロンプトテンプレートを使用してチェーンを実行

        Args:
            prompt_template: プロンプトテンプレート
            input_variables: テンプレート変数
            output_parser: 出力パーサー（Noneの場合はJSONパーサーを使用）
            temperature: 温度パラメータ
            max_tokens: 最大トークン数

        Returns:
            パース済みのレスポンス
        """
        try:
            # 一時的なLLMインスタンス（パラメータが指定された場合）
            llm = self.llm
            if temperature is not None or max_tokens is not None:
                llm = ChatOpenAI(
                    model=self.config["model"],
                    temperature=temperature if temperature is not None else self.config["temperature"],
                    max_tokens=max_tokens if max_tokens is not None else self.config["max_tokens"],
                    api_key=settings.OPENAI_API_KEY,
                    timeout=self.config["timeout"],
                    max_retries=self.config["max_retries"]
                )

            # 出力パーサーの決定
            if output_parser is None:
                output_parser = self.json_parser

            # チェーンを構築
            chain = prompt_template | llm | output_parser

            # 実行
            result = await chain.ainvoke(input_variables)

            return result

        except Exception as e:
            import traceback
            error_details = traceback.format_exc()
            self.logger.error(f"LangChain chain invocation failed: {str(e)}\n{error_details}")
            raise
