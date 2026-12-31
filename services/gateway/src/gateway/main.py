import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from gateway.config import Settings, load_settings
from gateway.harness_client import HarnessClient
from gateway.logging import configure_logging
from gateway.middleware import add_gateway_middleware
from gateway.rate_limit import InMemoryRateLimiter
from gateway.routes import router


def build_harness_client(settings: Settings) -> HarnessClient:
    timeout = httpx.Timeout(
        connect=settings.gateway_harness_connect_timeout_ms / 1000,
        read=settings.gateway_harness_read_timeout_ms / 1000,
        write=settings.gateway_harness_write_timeout_ms / 1000,
        pool=settings.gateway_harness_pool_timeout_ms / 1000,
    )
    client = httpx.AsyncClient(base_url=settings.gateway_harness_base_url, timeout=timeout)
    return HarnessClient(
        timeout=timeout,
        ready_timeout_ms=settings.gateway_ready_timeout_ms,
        correlation_id_header=settings.gateway_harness_correlation_id_header,
        client=client,
    )


def create_app(settings: Settings, harness_client_factory=build_harness_client) -> FastAPI:
    configure_logging(settings.gateway_log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        harness_client = harness_client_factory(settings)
        app.state.harness_client = harness_client
        app.state.rate_limiter = InMemoryRateLimiter(
            limit=settings.gateway_rate_limit_requests,
            window_seconds=settings.gateway_rate_limit_window_seconds,
        )
        app.state.read_rate_limiter = InMemoryRateLimiter(
            limit=settings.gateway_read_rate_limit_requests,
            window_seconds=settings.gateway_rate_limit_window_seconds,
        )
        try:
            yield
        finally:
            await harness_client.aclose()

    app = FastAPI(
        title="AI agent ingress gateway",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    origins = settings.parsed_allowed_origins()
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type", settings.gateway_harness_correlation_id_header],
        )
    add_gateway_middleware(app, settings)
    app.include_router(router)
    return app


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    logging.getLogger(__name__).info(
        "starting gateway",
        extra={"structured_fields": {"host": settings.gateway_host, "port": settings.gateway_container_port}},
    )
    uvicorn.run(
        app,
        host=settings.gateway_host,
        port=settings.gateway_container_port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
