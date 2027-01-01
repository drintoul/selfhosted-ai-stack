from dataclasses import dataclass

import httpx

from harness.adapters.firecrawl import FirecrawlScraperAdapter
from harness.adapters.ollama import OllamaInferenceAdapter
from harness.adapters.playwright import PlaywrightBrowserAdapter
from harness.adapters.qdrant import QdrantVectorAdapter
from harness.adapters.searxng import SearxngSearchAdapter
from harness.config import Settings
from harness.observability.langfuse import build_emitter
from harness.contracts.v1.inference import ModelRole


@dataclass
class LiveAdapters:
    inference: OllamaInferenceAdapter
    search: SearxngSearchAdapter
    scraper: FirecrawlScraperAdapter
    browser: PlaywrightBrowserAdapter
    vector: QdrantVectorAdapter
    langfuse_emitter: object = None

    async def aclose(self) -> None:
        await self.inference.aclose()
        await self.search.aclose()
        await self.scraper.aclose()
        await self.browser.aclose()
        await self.vector.aclose()


def build_live_adapters(settings: Settings) -> LiveAdapters:
    inference_timeout = httpx.Timeout(
        connect=settings.inference_connect_timeout_ms / 1000,
        read=settings.inference_read_timeout_ms / 1000,
        write=settings.inference_write_timeout_ms / 1000,
        pool=settings.inference_pool_timeout_ms / 1000,
    )
    langfuse_emitter = build_emitter(settings)
    inference_adapter = OllamaInferenceAdapter(
        base_url=settings.inference_base_url,
        role_models={
            ModelRole.ROUTER: settings.inference_router_model,
            ModelRole.SYNTHESIZER: settings.inference_synthesizer_model,
            ModelRole.EMBEDDINGS: settings.inference_embeddings_model,
        },
        embedding_num_threads=settings.inference_embedding_num_threads,
        timeout=inference_timeout,
        max_retries=settings.inference_max_retries,
        retry_backoff_ms=settings.inference_retry_backoff_ms,
        correlation_id_header=settings.harness_correlation_id_header,
        keep_alive=settings.inference_keep_alive,
        emitter=langfuse_emitter,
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


    qdrant_timeout = httpx.Timeout(
        connect=settings.qdrant_connect_timeout_ms / 1000,
        read=settings.qdrant_read_timeout_ms / 1000,
        write=settings.qdrant_write_timeout_ms / 1000,
        pool=settings.qdrant_pool_timeout_ms / 1000,
    )
    vector_adapter = QdrantVectorAdapter(
        base_url=settings.qdrant_base_url,
        api_key=settings.qdrant_api_key,
        collection=settings.qdrant_collection,
        distance=settings.qdrant_distance,
        inference_adapter=inference_adapter,
        timeout=qdrant_timeout,
        max_retries=settings.qdrant_max_retries,
        retry_backoff_ms=settings.qdrant_retry_backoff_ms,
        correlation_id_header=settings.harness_correlation_id_header,
        rerank_enabled=settings.rag_rerank_enabled,
        rerank_model=settings.rag_rerank_model,
        rerank_candidate_multiplier=settings.rag_rerank_candidate_multiplier,
    )

    return LiveAdapters(
        inference=inference_adapter,
        search=search_adapter,
        scraper=scraper_adapter,
        browser=browser_adapter,
        vector=vector_adapter,
        langfuse_emitter=langfuse_emitter,
    )
