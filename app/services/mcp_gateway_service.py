"""
MCP Gateway Service - 外部システム連携統一インターフェース
商用レベルの実装：認証、レート制限、リトライ、キャッシュ、エラーハンドリング
"""

import time
import json
import asyncio
from typing import Dict, Optional, Any
from datetime import datetime, timedelta
from httpx import AsyncClient, Timeout, Response
from loguru import logger

from app.core.config import settings
from app.models.mcp_schemas import MCPConnection, MCPRequest, MCPResponse


class RateLimitCounter:
    """レート制限カウンター"""
    def __init__(self):
        self.count: int = 0
        self.reset_time: float = time.time() + 60  # 1分後


class MCPGatewayService:
    """MCP Gateway Service - 外部システム連携の統一インターフェース"""

    def __init__(self):
        self.connections: Dict[str, MCPConnection] = {}
        self.http_clients: Dict[str, AsyncClient] = {}
        self.rate_limit_counters: Dict[str, RateLimitCounter] = {}
        self.oauth_token_cache: Dict[str, Dict[str, Any]] = {}  # connection_id -> {token, expires_at}
        self.response_cache: Dict[str, tuple[float, MCPResponse]] = {}  # cache_key -> (expires_at, response)

        self._initialize_connections()

    def _initialize_connections(self) -> None:
        """MCP接続設定の初期化"""
        # CRM接続設定
        self._register_connection({
            "id": "crm_system",
            "name": "Customer CRM",
            "endpoint": settings.CRM_MCP_ENDPOINT,
            "authentication": {
                "type": "oauth2",
                "credentials": {
                    "client_id": settings.CRM_CLIENT_ID,
                    "client_secret": settings.CRM_CLIENT_SECRET,
                    "token_url": settings.CRM_TOKEN_URL
                }
            },
            "rate_limit": {
                "requests_per_minute": 100,
                "requests_per_hour": 5000
            },
            "timeout_ms": 10000,
            "retry_config": {
                "max_attempts": 3,
                "backoff_factor": 2
            }
        })

        # 請求システム接続設定
        self._register_connection({
            "id": "billing_system",
            "name": "Billing System",
            "endpoint": settings.BILLING_MCP_ENDPOINT,
            "authentication": {
                "type": "api_key",
                "credentials": {
                    "api_key": settings.BILLING_API_KEY
                }
            },
            "rate_limit": {
                "requests_per_minute": 50,
                "requests_per_hour": 2000
            },
            "timeout_ms": 15000,
            "retry_config": {
                "max_attempts": 3,
                "backoff_factor": 2
            }
        })

        # ナレッジベース接続設定
        self._register_connection({
            "id": "knowledge_base",
            "name": "External Knowledge Base",
            "endpoint": settings.KNOWLEDGE_MCP_ENDPOINT,
            "authentication": {
                "type": "api_key",
                "credentials": {
                    "api_token": settings.KNOWLEDGE_API_TOKEN
                }
            },
            "rate_limit": {
                "requests_per_minute": 200,
                "requests_per_hour": 10000
            },
            "timeout_ms": 8000,
            "retry_config": {
                "max_attempts": 2,
                "backoff_factor": 1.5
            }
        })

        logger.info("MCP connections initialized", connection_count=len(self.connections))

    def _register_connection(self, connection_data: Dict[str, Any]) -> None:
        """MCP接続の登録"""
        connection = MCPConnection(**connection_data)
        self.connections[connection.id] = connection

        # HTTPクライアントの作成
        timeout = Timeout(timeout=connection.timeout_ms / 1000)
        self.http_clients[connection.id] = AsyncClient(
            base_url=connection.endpoint,
            timeout=timeout,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "CustomerSupportSystem/1.0",
                "X-Client-Version": "1.0.0"
            }
        )

        # レート制限カウンターの初期化
        self.rate_limit_counters[connection.id] = RateLimitCounter()

        logger.info("MCP connection registered", connection_id=connection.id, endpoint=connection.endpoint)

    async def execute_request(self, connection_id: str, request: MCPRequest) -> MCPResponse:
        """MCPリクエスト実行"""
        start_time = time.time()

        try:
            # 接続確認
            connection = self.connections.get(connection_id)
            if not connection:
                raise ValueError(f"MCP connection '{connection_id}' not found")

            # レート制限チェック
            await self._check_rate_limit(connection_id, connection)

            # キャッシュ確認（GETリクエストのみ）
            if request.method == "GET":
                cached_response = self._get_cached_response(connection_id, request)
                if cached_response:
                    cached_response.metadata["cached"] = True
                    return cached_response

            # 認証ヘッダーの取得
            auth_headers = await self._get_auth_headers(connection)

            # HTTPリクエスト実行（リトライ付き）
            http_client = self.http_clients[connection_id]
            response = await self._execute_http_request(
                http_client, request, connection, auth_headers
            )

            # レスポンス構築
            mcp_response = MCPResponse(
                success=True,
                data=response.json() if response.content else None,
                metadata={
                    "connection_id": connection_id,
                    "response_time_ms": int((time.time() - start_time) * 1000),
                    "cached": False,
                    "timestamp": datetime.utcnow().isoformat()
                }
            )

            # レスポンスキャッシュ（GETリクエストのみ）
            if request.method == "GET":
                self._cache_response(connection_id, request, mcp_response)

            # レート制限カウンター更新
            self._update_rate_limit_counter(connection_id)

            logger.info(
                "MCP request successful",
                connection_id=connection_id,
                resource=request.resource,
                response_time_ms=mcp_response.metadata["response_time_ms"]
            )

            return mcp_response

        except Exception as e:
            error_response = MCPResponse(
                success=False,
                error={
                    "code": getattr(e, "code", "MCP_REQUEST_FAILED"),
                    "message": str(e),
                    "details": {}
                },
                metadata={
                    "connection_id": connection_id,
                    "response_time_ms": int((time.time() - start_time) * 1000),
                    "cached": False,
                    "timestamp": datetime.utcnow().isoformat()
                }
            )

            logger.error(
                "MCP request failed",
                connection_id=connection_id,
                resource=request.resource if hasattr(request, "resource") else "unknown",
                error=str(e),
                response_time_ms=error_response.metadata["response_time_ms"]
            )

            return error_response

    async def _get_auth_headers(self, connection: MCPConnection) -> Dict[str, str]:
        """認証ヘッダーの取得"""
        auth_type = connection.authentication.get("type")
        credentials = connection.authentication.get("credentials", {})

        if auth_type == "api_key":
            if "api_key" in credentials:
                return {"Authorization": f"Bearer {credentials['api_key']}"}
            elif "api_token" in credentials:
                return {"X-API-Token": credentials["api_token"]}

        elif auth_type == "oauth2":
            access_token = await self._get_oauth2_token(connection)
            return {"Authorization": f"Bearer {access_token}"}

        elif auth_type == "basic":
            username = credentials.get("username", "")
            password = credentials.get("password", "")
            import base64
            encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
            return {"Authorization": f"Basic {encoded}"}

        return {}

    async def _get_oauth2_token(self, connection: MCPConnection) -> str:
        """OAuth2トークン取得（キャッシュ付き）"""
        connection_id = connection.id

        # キャッシュからトークン取得
        if connection_id in self.oauth_token_cache:
            cached = self.oauth_token_cache[connection_id]
            if time.time() < cached["expires_at"]:
                return cached["token"]

        # 新しいトークン取得
        credentials = connection.authentication.get("credentials", {})
        token_url = credentials.get("token_url")

        if not token_url:
            raise ValueError("OAuth2 token_url is required")

        async with AsyncClient() as client:
            response = await client.post(
                token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": credentials.get("client_id", ""),
                    "client_secret": credentials.get("client_secret", "")
                }
            )
            response.raise_for_status()
            token_data = response.json()

        access_token = token_data.get("access_token")
        expires_in = token_data.get("expires_in", 3600)

        # トークンをキャッシュ（有効期限の90%でキャッシュ）
        self.oauth_token_cache[connection_id] = {
            "token": access_token,
            "expires_at": time.time() + (expires_in * 0.9)
        }

        return access_token

    async def _check_rate_limit(self, connection_id: str, connection: MCPConnection) -> None:
        """レート制限チェック"""
        counter = self.rate_limit_counters.get(connection_id)
        if not counter:
            counter = RateLimitCounter()
            self.rate_limit_counters[connection_id] = counter

        # カウンターリセット判定
        if time.time() > counter.reset_time:
            counter.count = 0
            counter.reset_time = time.time() + 60  # 1分後

        # レート制限チェック
        rate_limit = connection.rate_limit.get("requests_per_minute", 100)
        if counter.count >= rate_limit:
            wait_time = counter.reset_time - time.time()
            raise ValueError(f"Rate limit exceeded. Wait {wait_time:.0f}s before next request.")

    def _update_rate_limit_counter(self, connection_id: str) -> None:
        """レート制限カウンター更新"""
        counter = self.rate_limit_counters.get(connection_id)
        if counter:
            counter.count += 1

    async def _execute_http_request(
        self,
        http_client: AsyncClient,
        request: MCPRequest,
        connection: MCPConnection,
        auth_headers: Dict[str, str]
    ) -> Response:
        """HTTPリクエスト実行（リトライ付き）"""
        retry_config = connection.retry_config
        max_attempts = retry_config.get("max_attempts", 3)
        backoff_factor = retry_config.get("backoff_factor", 2)

        last_error = None

        for attempt in range(1, max_attempts + 1):
            try:
                headers = {**(auth_headers or {}), **(request.headers or {})}

                if request.method == "GET":
                    response = await http_client.get(
                        request.resource,
                        params=request.parameters,
                        headers=headers,
                        timeout=request.timeout or connection.timeout_ms / 1000
                    )
                elif request.method == "POST":
                    response = await http_client.post(
                        request.resource,
                        json=request.parameters,
                        headers=headers,
                        timeout=request.timeout or connection.timeout_ms / 1000
                    )
                elif request.method == "PUT":
                    response = await http_client.put(
                        request.resource,
                        json=request.parameters,
                        headers=headers,
                        timeout=request.timeout or connection.timeout_ms / 1000
                    )
                elif request.method == "DELETE":
                    response = await http_client.delete(
                        request.resource,
                        headers=headers,
                        timeout=request.timeout or connection.timeout_ms / 1000
                    )
                else:
                    raise ValueError(f"Unsupported HTTP method: {request.method}")

                response.raise_for_status()
                return response

            except Exception as e:
                last_error = e

                if attempt < max_attempts:
                    delay = (backoff_factor ** (attempt - 1)) * 1.0  # 秒単位
                    await asyncio.sleep(delay)

                    logger.warning(
                        "MCP request retry",
                        connection_id=connection.id,
                        attempt=attempt,
                        delay_ms=int(delay * 1000),
                        error=str(e)
                    )

        raise last_error or Exception("Max retry attempts exceeded")

    def _get_cached_response(self, connection_id: str, request: MCPRequest) -> Optional[MCPResponse]:
        """レスポンスキャッシュの取得"""
        cache_key = self._get_cache_key(connection_id, request)
        if cache_key in self.response_cache:
            expires_at, response = self.response_cache[cache_key]
            if time.time() < expires_at:
                return response
            else:
                del self.response_cache[cache_key]
        return None

    def _cache_response(self, connection_id: str, request: MCPRequest, response: MCPResponse) -> None:
        """レスポンスキャッシュの保存"""
        cache_key = self._get_cache_key(connection_id, request)
        cache_ttl = 300  # 5分間キャッシュ
        expires_at = time.time() + cache_ttl
        self.response_cache[cache_key] = (expires_at, response)

    def _get_cache_key(self, connection_id: str, request: MCPRequest) -> str:
        """キャッシュキーの生成"""
        return f"mcp_cache:{connection_id}:{request.method}:{request.resource}:{json.dumps(request.parameters or {}, sort_keys=True)}"

    async def health_check(self) -> Dict[str, bool]:
        """接続ヘルスチェック"""
        results = {}

        for connection_id in self.connections.keys():
            try:
                response = await self.execute_request(
                    connection_id,
                    MCPRequest(method="GET", resource="/health", timeout=5)
                )
                results[connection_id] = response.success
            except Exception:
                results[connection_id] = False

        return results

    def get_connection_stats(self) -> Dict[str, Any]:
        """接続統計情報取得"""
        stats = {}

        for connection_id, connection in self.connections.items():
            counter = self.rate_limit_counters.get(connection_id)
            stats[connection_id] = {
                "name": connection.name,
                "endpoint": connection.endpoint,
                "rate_limit": connection.rate_limit,
                "current_requests": counter.count if counter else 0,
                "reset_time": counter.reset_time if counter else None
            }

        return stats
