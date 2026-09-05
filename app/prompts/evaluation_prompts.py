"""
品質評価用プロンプトテンプレート
"""

from typing import Dict, Any
from langchain_core.prompts import ChatPromptTemplate


class ConsistencyEvaluationPromptTemplate:
    """一貫性評価用プロンプトテンプレート"""

    @staticmethod
    def create() -> ChatPromptTemplate:
        """一貫性評価用プロンプトテンプレートを作成"""
        system_template = """You are a quality evaluation expert. Evaluate the consistency between two related fields in an AI analysis result.

Return a JSON object with the following structure:
{{
    "consistent": true/false,
    "confidence": 0.0-1.0,
    "reasoning": "brief explanation of why they are consistent or inconsistent"
}}"""

        human_template = """Evaluate the consistency between the following fields:

Field 1 ({field1_name}): {field1_value}
Field 2 ({field2_name}): {field2_value}

Context: {context}"""

        return ChatPromptTemplate.from_messages([
            ("system", system_template),
            ("human", human_template)
        ])


class ToneEvaluationPromptTemplate:
    """トーン評価用プロンプトテンプレート"""

    @staticmethod
    def create() -> ChatPromptTemplate:
        """トーン評価用プロンプトテンプレートを作成"""
        system_template = """You are a tone evaluation expert. Evaluate whether the tone of a customer support response matches the expected tone.

Return a JSON object with the following structure:
{{
    "appropriate": true/false,
    "detected_tone": "empathetic|professional|friendly|other",
    "confidence": 0.0-1.0,
    "reasoning": "brief explanation of the tone evaluation"
}}"""

        human_template = """Evaluate the tone of the following customer support response:

Expected tone: {expected_tone}
Response text: {text}

Context: {context}"""

        return ChatPromptTemplate.from_messages([
            ("system", system_template),
            ("human", human_template)
        ])


class UsefulnessEvaluationPromptTemplate:
    """有用性評価用プロンプトテンプレート"""

    @staticmethod
    def create() -> ChatPromptTemplate:
        """有用性評価用プロンプトテンプレートを作成"""
        system_template = """You are a usefulness evaluation expert. Evaluate whether a generated customer support response is helpful and addresses the customer's query.

Return a JSON object with the following structure:
{{
    "useful": true/false,
    "helpfulness_score": 0.0-1.0,
    "confidence": 0.0-1.0,
    "reasoning": "brief explanation of the usefulness evaluation",
    "missing_elements": ["list of elements that would make the response more useful"]
}}"""

        human_template = """Evaluate the usefulness of the following customer support response:

Original query: {original_query}
Generated response: {generated_response}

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
            if context.get("knowledge_articles"):
                articles = context["knowledge_articles"]
                context_parts.append(f"Knowledge articles referenced: {len(articles)}")

            if context.get("similar_tickets"):
                tickets = context["similar_tickets"]
                context_parts.append(f"Similar tickets referenced: {len(tickets)}")

        return "\n".join(context_parts) if context_parts else ""
