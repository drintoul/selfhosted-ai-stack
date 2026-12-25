import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI

from harness.adapters.firecrawl import FirecrawlScraperAdapter
from harness.adapters.ollama import OllamaInferenceAdapter
from harness.adapters.playwright import PlaywrightBrowserAdapter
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
        firecrawl_timeout = httpx.Timeout(
            connect=settings.firecrawl_connect_timeout_ms / 1000,
            read=settings.firecrawl_read_timeout_ms / 1000,
            write=settings.firecrawl_write_timeout_ms / 1000,
            pool=settings.firecrawl_pool_timeout_ms / 1000,
        )
        scraper_adapter = FirecrawlScraperAdapter(
            base_url=settings.firecrawl_base_url,
            token=settings.firecrawl_token,
            timeout=firecrawl_timeout,
            max_retries=settings.firecrawl_max_retries,
            retry_backoff_ms=settings.firecrawl_retry_backoff_ms,
            crawl_poll_interval_ms=settings.firecrawl_crawl_poll_interval_ms,
            correlation_id_header=settings.harness_correlation_id_header,
        )
        playwright_timeout = httpx.Timeout(
            connect=settings.playwright_connect_timeout_ms / 1000,
            read=settings.playwright_read_timeout_ms / 1000,
            write=settings.playwright_write_timeout_ms / 1000,
            pool=settings.playwright_pool_timeout_ms / 1000,
        )
        browser_adapter = PlaywrightBrowserAdapter(
            base_url=settings.playwright_base_url,
            timeout=playwright_timeout,
            max_retries=settings.playwright_max_retries,
            retry_backoff_ms=settings.playwright_retry_backoff_ms,
            correlation_id_header=settings.harness_correlation_id_header,
        )
        app.state.inference_adapter = inference_adapter
        app.state.search_adapter = search_adapter
        app.state.scraper_adapter = scraper_adapter
        app.state.browser_adapter = browser_adapter
        try:
            yield
        finally:
            await inference_adapter.aclose()
            await search_adapter.aclose()
            await scraper_adapter.aclose()
            await browser_adapter.aclose()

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
