from pydantic import BaseModel
from typing import Literal, Dict, Any, Optional
from datetime import datetime


class MCPConnection(BaseModel):
    """MCP接続設定"""
    id: str
    name: str
    endpoint: str
    authentication: Dict[str, Any]  # type, credentials
    rate_limit: Dict[str, int]  # requests_per_minute, requests_per_hour
    timeout_ms: int
    retry_config: Dict[str, Any]  # max_attempts, backoff_factor


class MCPRequest(BaseModel):
    """MCPリクエスト定義"""
    method: Literal["GET", "POST", "PUT", "DELETE"]
    resource: str
    parameters: Optional[Dict[str, Any]] = None
    headers: Optional[Dict[str, str]] = None
    timeout: Optional[int] = None


class MCPResponse(BaseModel):
    """MCPレスポンス定義"""
    success: bool
    data: Optional[Any] = None
    error: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any]  # connection_id, response_time_ms, cached, timestamp
