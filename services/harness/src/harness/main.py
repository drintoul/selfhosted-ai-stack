import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI

from harness.adapters.ollama import OllamaInferenceAdapter
from harness.adapters.searxng import SearxngSearchAdapter
from harness.api.middleware import CorrelationIdMiddleware
from harness.api.routes import router
from harness.config import Settings, load_settings
from harness.contracts.v1.inference import ModelRole
from harness.logging import configure_logging


def create_app(settings: Settings) -> FastAPI:
    configure_logging(settings.harness_log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        timeout = httpx.Timeout(
            connect=settings.inference_connect_timeout_ms / 1000,
            read=settings.inference_read_timeout_ms / 1000,
            write=settings.inference_write_timeout_ms / 1000,
            pool=settings.inference_pool_timeout_ms / 1000,
        )
        inference_adapter = OllamaInferenceAdapter(
            base_url=settings.inference_base_url,
            role_models={
                ModelRole.ROUTER: settings.inference_router_model,
                ModelRole.SYNTHESIZER: settings.inference_synthesizer_model,
                ModelRole.EMBEDDINGS: settings.inference_embeddings_model,
            },
            timeout=timeout,
            max_retries=settings.inference_max_retries,
            retry_backoff_ms=settings.inference_retry_backoff_ms,
            correlation_id_header=settings.harness_correlation_id_header,
        )
        search_timeout = httpx.Timeout(
            connect=settings.searxng_connect_timeout_ms / 1000,
            read=settings.searxng_read_timeout_ms / 1000,
            write=settings.searxng_write_timeout_ms / 1000,
            pool=settings.searxng_pool_timeout_ms / 1000,
        )
        search_adapter = SearxngSearchAdapter(
            base_url=settings.searxng_base_url,
            timeout=search_timeout,
            max_retries=settings.searxng_max_retries,
            retry_backoff_ms=settings.searxng_retry_backoff_ms,
            correlation_id_header=settings.harness_correlation_id_header,
        )
        app.state.inference_adapter = inference_adapter
        app.state.search_adapter = search_adapter
        try:
            yield
        finally:
            await inference_adapter.aclose()
            await search_adapter.aclose()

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
