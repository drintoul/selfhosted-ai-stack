import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from harness.adapters.live import build_live_adapters
from harness.api.middleware import CorrelationIdMiddleware
from harness.api.routes import router
from harness.config import Settings, load_settings
from harness.logging import configure_logging
from harness.persistence.audit import ensure_audit_schema
from harness.persistence.postgres import open_postgres_checkpointer


def create_app(settings: Settings, checkpointer_factory=open_postgres_checkpointer) -> FastAPI:
    configure_logging(settings.harness_log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        adapters = build_live_adapters(settings)
        checkpointer_resources = await checkpointer_factory(settings)
        app.state.checkpointer = checkpointer_resources.saver
        app.state.postgres_pool = getattr(checkpointer_resources, "pool", None)
        if app.state.postgres_pool is not None:
            await ensure_audit_schema(app.state.postgres_pool)
        app.state.inference_adapter = adapters.inference
        app.state.search_adapter = adapters.search
        app.state.scraper_adapter = adapters.scraper
        app.state.browser_adapter = adapters.browser
        app.state.vector_adapter = adapters.vector
        try:
            yield
        finally:
            await adapters.aclose()
            await checkpointer_resources.aclose()

    app = FastAPI(
        title="AI agent harness",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.add_middleware(CorrelationIdMiddleware, header_name=settings.harness_correlation_id_header)
    app.include_router(router)
    return app


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    logging.getLogger(__name__).info(
        "starting harness",
        extra={"structured_fields": {"host": settings.harness_host, "port": settings.harness_container_port}},
    )
    uvicorn.run(
        app,
        host=settings.harness_host,
        port=settings.harness_container_port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
