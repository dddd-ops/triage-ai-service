"""
Bedrock Service - Amazon Bedrock 経由で Claude を呼ぶ係（第2期-4・2026-09-14）

役割は「分類」1本だけ。OpenAI 経路（langchain_service.py）と同じプロンプト文面を
そのまま Claude に渡し、返ってきた本文から JSON を取り出して返す。
緊急度・感情・回答案・品質評価は従来どおり OpenAI 経路が担当する。

呼び出しの形：
    system（指示文・カテゴリ定義・例文）＋ user（件名と本文） → Claude → JSON 文字列 → dict

OpenAI 経路との違い（README_構成メモ.md 10章に整理）：
- JSON モード（構造化出力）が Bedrock では使えないため、指示文の末尾で「JSON だけ返す」と頼み、
  本文から波括弧の範囲を取り出す（parse_json_block）。
- Claude 5 系（Opus 5・Sonnet 5）は temperature を受け付けない（400 エラー）ため渡さない。
  OpenAI 側は temperature 0.0 で固定しているので、再現性の条件が揃わない点は比較表の注記に書く。
- 認証は AWS の資格情報（アクセスキー／プロファイル／ロール）。API キー1本ではない。
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from loguru import logger

from app.core.config import settings


# 指示文の末尾に足す1行。OpenAI 側は JSON モードで形式を強制しているので、その代わり
JSON_ONLY_INSTRUCTION = "Respond with the JSON object only. No prose before or after it, and no code fences."


@dataclass
class BedrockReply:
    """1回の呼び出しの結果。data が本体、usage と model は費用と比較表の記録用"""
    data: Dict[str, Any]
    usage: Dict[str, int] = field(default_factory=dict)
    model: str = ""
    raw_text: str = ""

    @property
    def total_tokens(self) -> int:
        return int(self.usage.get("input_tokens", 0)) + int(self.usage.get("output_tokens", 0))


def build_classification_messages(ticket_title: str, ticket_content: str, context_info: str = "") -> Tuple[str, str]:
    """OpenAI 経路と同じ分類プロンプト（ClassificationPromptTemplate）を、
    Bedrock に渡す system／user の2本の文字列に展開する。

    同じ指示文で精度を比べるため、ここでは文面を変えない。
    足すのは JSON だけ返せという末尾の1行のみ（OpenAI 側の JSON モードの代わり）。
    """
    from app.prompts.task_prompts import ClassificationPromptTemplate

    template = ClassificationPromptTemplate.create()
    messages = template.format_messages(
        ticket_title=ticket_title,
        ticket_content=ticket_content,
        context_info=context_info or "",
    )
    system_text = messages[0].content.rstrip() + "\n\n" + JSON_ONLY_INSTRUCTION
    user_text = messages[1].content
    return system_text, user_text


def _loads_tolerant(candidate: str) -> Any:
    """json.loads。失敗したら、閉じ括弧の直前に残った「,」を取り除いてもう一度読む。
    Sonnet 5 が30件中3〜4件 `..., }` の形で返し、フォールバックに落ちていた（2026-11-29 の再測定で確認）"""
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", candidate))


def parse_json_block(text: str) -> Dict[str, Any]:
    """本文から JSON オブジェクトを1つ取り出す。

    そのまま JSON なら json.loads、コードフェンス（```json ... ```）で囲まれていれば中身、
    前後に説明文が付いていれば最初の「{」から最後の「}」までを読む。
    どれでも読めなければ ValueError（呼び出し側でフォールバックに落ちる）。
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Bedrock の応答が空です")
    candidate = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", candidate, re.S)
    if fenced:
        candidate = fenced.group(1).strip()
    try:
        parsed = _loads_tolerant(candidate)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"応答に JSON オブジェクトが見つかりません: {text[:200]!r}")
    parsed = _loads_tolerant(candidate[start:end + 1])
    if not isinstance(parsed, dict):
        raise ValueError(f"応答の JSON がオブジェクトではありません: {text[:200]!r}")
    return parsed


class BedrockService:
    """Bedrock の Claude を呼ぶ係。分類専用"""

    def __init__(
        self,
        client: Optional[Any] = None,
        model_id: Optional[str] = None,
        region: Optional[str] = None,
        max_tokens: Optional[int] = None,
        timeout: float = 60.0,
        max_retries: int = 2,
    ) -> None:
        self.model_id = model_id or settings.BEDROCK_MODEL_ID
        self.region = region or settings.BEDROCK_REGION
        self.max_tokens = max_tokens or settings.BEDROCK_MAX_TOKENS
        self.timeout = timeout
        self.max_retries = max_retries
        # テストでは偽クライアントを注入する。実クライアントは初回の呼び出し時に作る
        self._client = client
        self.logger = logger
        self.last_usage: Optional[Dict[str, int]] = None
        # エラー文に出す呼び先の名前と、認証で見直す場所（Claude API 版が上書きする）
        self.label = "Bedrock"
        self.auth_hint = "AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY（.env）を確認"

    @property
    def client(self) -> Any:
        if self._client is None:
            from anthropic import AsyncAnthropicBedrockMantle

            # 資格情報は AWS の標準の順で解決される：
            # 引数 → 環境変数（AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN）
            # → ~/.aws の設定ファイル（プロファイル）→ ロール。.env の値は load_dotenv で環境変数に入る
            self._client = AsyncAnthropicBedrockMantle(
                aws_region=self.region,
                timeout=self.timeout,
                max_retries=self.max_retries,
            )
        return self._client

    async def complete_json(self, system_text: str, user_text: str) -> BedrockReply:
        """system と user を渡し、JSON を dict にして返す。失敗は例外で上げる"""
        import anthropic

        try:
            response = await self.client.messages.create(
                model=self.model_id,
                max_tokens=self.max_tokens,
                system=system_text,
                messages=[{"role": "user", "content": user_text}],
            )
        except anthropic.AuthenticationError as e:
            raise RuntimeError(f"{self.label} の認証に失敗。{self.auth_hint}") from e
        except anthropic.PermissionDeniedError as e:
            raise RuntimeError(
                f"{self.label} の権限不足。モデル {self.model_id} を使う権限があるか確認"
                "（Bedrock なら IAM の bedrock-mantle 権限とアカウントの上限値）"
            ) from e
        except anthropic.NotFoundError as e:
            raise RuntimeError(f"モデル {self.model_id} が見つからない。モデルIDの綴りと提供先を確認") from e
        except anthropic.RateLimitError as e:
            raise RuntimeError(f"{self.label} のレート制限または上限超過: {e.message}") from e
        except anthropic.APIStatusError as e:
            raise RuntimeError(f"{self.label} API エラー（HTTP {e.status_code}）: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise RuntimeError(f"{self.label} に接続できない: {e}") from e

        if getattr(response, "stop_reason", None) == "refusal":
            raise RuntimeError(f"{self.label}（Claude）が応答を拒否しました（stop_reason=refusal）")

        text = "".join(
            getattr(block, "text", "") for block in response.content if getattr(block, "type", "") == "text"
        )
        usage_obj = getattr(response, "usage", None)
        usage = {
            "input_tokens": int(getattr(usage_obj, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(usage_obj, "output_tokens", 0) or 0),
        }
        data = parse_json_block(text)
        self.last_usage = usage  # 直近の内訳（比較スクリプトが費用の記録に使う）
        self.logger.info(
            "Claude classification completed",
            provider=self.label,
            model=self.model_id,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
        )
        return BedrockReply(data=data, usage=usage, model=self.model_id, raw_text=text)

    async def classify(self, ticket_title: str, ticket_content: str, context_info: str = "") -> BedrockReply:
        """分類1件。OpenAI 経路と同じプロンプトを組み立てて呼ぶ"""
        system_text, user_text = build_classification_messages(ticket_title, ticket_content, context_info)
        return await self.complete_json(system_text, user_text)


class ClaudeApiService(BedrockService):
    """Anthropic の Claude API を直接呼ぶ係（2026-11-21 追加）。

    Bedrock の新しい窓口（bedrock-mantle）は Claude API と同じ呼び出し形式なので、
    違いは「接続口の作り方」と「モデルIDの書き方」の2点だけ。プロンプトの展開・JSON の取り出し・
    エラーの扱いは BedrockService をそのまま使う。
      - 認証：AWS の資格情報ではなく API キー1本（.env の ANTHROPIC_API_KEY）
      - モデルID：接頭辞なし（claude-opus-5）。Bedrock は anthropic.claude-opus-5

    精度の比較が目的なので、拒否時に別モデルへ自動で切り替える機能（fallbacks）は使わない
    （切り替わると、どのモデルの成績か分からなくなるため）。拒否は例外にしてフォールバック表示に倒す。
    """

    def __init__(
        self,
        client: Optional[Any] = None,
        model_id: Optional[str] = None,
        max_tokens: Optional[int] = None,
        timeout: float = 60.0,
        max_retries: int = 2,
    ) -> None:
        super().__init__(
            client=client,
            model_id=model_id or settings.ANTHROPIC_MODEL_ID,
            region="global",
            max_tokens=max_tokens or settings.BEDROCK_MAX_TOKENS,
            timeout=timeout,
            max_retries=max_retries,
        )
        self.label = "Claude API"
        self.auth_hint = "ANTHROPIC_API_KEY（.env）を確認"

    @property
    def client(self) -> Any:
        if self._client is None:
            from anthropic import AsyncAnthropic

            # API キーは環境変数 ANTHROPIC_API_KEY から SDK が読む（.env の値は load_dotenv で環境変数に入る）
            self._client = AsyncAnthropic(timeout=self.timeout, max_retries=self.max_retries)
        return self._client
