import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from mcp.server.transport_security import TransportSecuritySettings

from mcp_server.config import Settings, load_settings
from mcp_server.harness_client import HarnessClient, HarnessClientError, HarnessClientTimeout
from mcp_server.logging import configure_logging
from mcp_server.middleware import MCPBoundaryMiddleware
from mcp_server.rate_limit import InMemoryRateLimiter
from mcp_server.server import build_mcp_server

logger = logging.getLogger(__name__)


def build_harness_client(settings: Settings) -> HarnessClient:
    timeout = httpx2.Timeout(
        connect=settings.mcp_harness_connect_timeout_ms / 1000,
        read=settings.mcp_harness_read_timeout_ms / 1000,
        write=settings.mcp_harness_write_timeout_ms / 1000,
        pool=settings.mcp_harness_pool_timeout_ms / 1000,
    )
    client = httpx2.AsyncClient(base_url=settings.mcp_harness_base_url, timeout=timeout)
    return HarnessClient(
        timeout=timeout,
        ready_timeout_ms=settings.mcp_ready_timeout_ms,
        correlation_id_header=settings.mcp_harness_correlation_id_header,
        client=client,
    )


async def healthz(_request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def readyz(request: Request) -> JSONResponse:
    client = request.app.state.harness_client
    try:
        response = await client.health()
    except HarnessClientTimeout:
        return JSONResponse(status_code=503, content={"detail": "harness health check timed out"})
    except HarnessClientError:
        return JSONResponse(status_code=503, content={"detail": "harness unavailable"})
    if response.status_code != 200:
        return JSONResponse(status_code=503, content={"detail": "harness is not healthy"})
    try:
        data = response.json()
    except ValueError:
        return JSONResponse(status_code=503, content={"detail": "harness health response is malformed"})
    if data.get("status") != "ok":
        return JSONResponse(status_code=503, content={"detail": "harness is not healthy"})
    return JSONResponse({"status": "ready", "harness": "ok"})


def create_app(settings: Settings, harness_client_factory=build_harness_client) -> Starlette:
    configure_logging(settings.mcp_log_level)
    harness_client = harness_client_factory(settings)
    mcp_server = build_mcp_server(harness_client)
    mcp_asgi_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=False,
        max_request_body_size=settings.mcp_max_request_bytes,
        session_idle_timeout=settings.mcp_session_idle_timeout_seconds,
        max_sessions=settings.mcp_max_sessions,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.parsed_allowed_hosts(),
            allowed_origins=settings.parsed_allowed_origins(),
        ),
    )

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            try:
                yield
            finally:
                await harness_client.aclose()

    app = Starlette(
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/readyz", readyz, methods=["GET"]),
            Mount("/", app=mcp_asgi_app),
        ],
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.harness_client = harness_client
    app.state.rate_limiter = InMemoryRateLimiter(
        limit=settings.mcp_rate_limit_requests,
        window_seconds=settings.mcp_rate_limit_window_seconds,
    )
    app.add_middleware(MCPBoundaryMiddleware, settings=settings, rate_limiter=app.state.rate_limiter)
    return app


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    logger.info(
        "starting MCP server",
        extra={"structured_fields": {"host": settings.mcp_host, "port": settings.mcp_container_port}},
    )
    uvicorn.run(
        app,
        host=settings.mcp_host,
        port=settings.mcp_container_port,
        log_config=None,
        access_log=False,
    )
