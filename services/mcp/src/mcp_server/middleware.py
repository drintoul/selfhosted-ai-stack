import hashlib
import json
import time
import uuid

from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_server.auth import authenticate_bearer
from mcp_server.config import Settings
from mcp_server.logging import correlation_id_context
from mcp_server.rate_limit import InMemoryRateLimiter

import logging

logger = logging.getLogger(__name__)


def _header_value(scope: Scope, name: str) -> str | None:
    expected = name.lower().encode("latin-1")
    for key, value in scope.get("headers", []):
        if key.lower() == expected:
            return value.decode("latin-1")
    return None


async def _send_json(send: Send, *, status_code: int, payload: dict[str, str], extra_headers: list[tuple[bytes, bytes]] | None = None) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    headers.extend(extra_headers or [])
    await send({"type": "http.response.start", "status": status_code, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class MCPBoundaryMiddleware:
    """Static bearer authentication, per-token rate limiting, and access logging."""

    def __init__(self, app: ASGIApp, *, settings: Settings, rate_limiter: InMemoryRateLimiter) -> None:
        self.app = app
        self.settings = settings
        self.rate_limiter = rate_limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        correlation_token = correlation_id_context.set(str(uuid.uuid4()))
        status_code = 500

        async def send_with_status_capture(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            path = scope.get("path", "")
            protected = path == "/mcp" or path.startswith("/mcp/")
            early_response = None
            if protected:
                token = authenticate_bearer(_header_value(scope, "authorization"), self.settings.mcp_api_key)
                if token is None:
                    early_response = (
                        401,
                        {"detail": "unauthorized"},
                        [(b"www-authenticate", b"Bearer")],
                    )
                else:
                    rate_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
                    allowed, retry_after = self.rate_limiter.check(rate_key)
                    if not allowed:
                        early_response = (
                            429,
                            {"detail": "rate limit exceeded"},
                            [(b"retry-after", str(retry_after).encode("ascii"))],
                        )

            if early_response is not None:
                response_status, payload, headers = early_response
                await _send_json(send_with_status_capture, status_code=response_status, payload=payload, extra_headers=headers)
            else:
                await self.app(scope, receive, send_with_status_capture)
        finally:
            transport_correlation_id = scope.get("mcp_server.correlation_id")
            if isinstance(transport_correlation_id, str):
                correlation_id_context.set(transport_correlation_id)
            latency_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "request completed",
                extra={
                    "structured_fields": {
                        "route": scope.get("path", ""),
                        "method": scope.get("method", ""),
                        "status_code": status_code,
                        "latency_ms": round(latency_ms, 3),
                    }
                },
            )
            correlation_id_context.reset(correlation_token)
