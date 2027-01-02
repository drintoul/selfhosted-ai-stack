import asyncio
import uuid
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from harness.adapters.live import build_live_adapters
from harness.api.middleware import CorrelationIdMiddleware
from harness.api.routes import router
from harness.config import Settings, load_settings
from harness.contracts.v1.inference import EmbeddingRequest, InferenceMessage, InferenceRequest, ModelRole
from harness.logging import configure_logging
from harness.persistence.audit import ensure_audit_schema
from harness.rag.pipeline import ingest_document
from harness.rag.sources import SourceRefreshScheduler, ensure_sources_schema
from harness.persistence.postgres import open_postgres_checkpointer
from harness.runs import RunRegistry, ensure_runs_schema




async def warmup_inference_models(inference_adapter, *, attempts: int = 3, retry_delay_s: float = 5.0) -> None:
    """Preload router, synthesizer, and embeddings models so first-use runs stay warm.

    Runs as a background task so startup is never blocked by cold model loads.
    Failures are logged and retried a bounded number of times; they never crash
    the service because Ollama may simply still be starting.
    """
    logger = logging.getLogger(__name__)
    distinct_chat_models = set()
    for attempt in range(attempts):
        try:
            for role in (ModelRole.ROUTER, ModelRole.SYNTHESIZER):
                model = inference_adapter.role_models.get(role)
                if model in distinct_chat_models:
                    continue
                await inference_adapter.generate(
                    InferenceRequest(
                        role=role,
                        messages=[InferenceMessage(role="user", content="warmup")],
                        max_tokens=1,
                        temperature=0.0,
                    )
                )
                distinct_chat_models.add(model)
            await inference_adapter.embed(EmbeddingRequest(inputs=["warmup"]))
        except Exception as exc:
            if attempt + 1 >= attempts:
                logger.warning("inference warmup failed permanently; first requests may cold-load models", extra={"structured_fields": {"reason": str(exc)[:200]}})
            else:
                logger.info("inference warmup attempt failed; retrying", extra={"structured_fields": {"attempt": attempt + 1}})
                await asyncio.sleep(retry_delay_s)
            continue
        logger.info("inference warmup completed", extra={"structured_fields": {"chat_models": sorted(str(model) for model in distinct_chat_models)}})
        return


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
        app.state.langfuse_emitter = adapters.langfuse_emitter
        registry = None
        scheduler = None
        if app.state.postgres_pool is not None:
            await ensure_sources_schema(app.state.postgres_pool)
            await ensure_runs_schema(app.state.postgres_pool)
            registry = RunRegistry(settings=settings, adapters=adapters, checkpointer=checkpointer_resources.saver, pool=app.state.postgres_pool, emitter=adapters.langfuse_emitter)
            app.state.run_registry = registry
            await registry.recover_interrupted()
        if app.state.postgres_pool is not None:
            async def scheduled_ingest(payload, collection, url):
                return await ingest_document(
                    payload,
                    settings=settings,
                    scraper_adapter=adapters.scraper,
                    browser_adapter=adapters.browser,
                    vector_adapter=adapters.vector,
                    correlation_id=str(uuid.uuid4()),
                    replace_existing_source=True,
                )

            scheduler = SourceRefreshScheduler(app.state.postgres_pool, scheduled_ingest)
            scheduler.start()
        warmup_task = asyncio.create_task(warmup_inference_models(adapters.inference))
        try:
            yield
        finally:
            warmup_task.cancel()
            if scheduler is not None:
                await scheduler.aclose()
            if registry is not None:
                await registry.aclose()
            try:
                await warmup_task
            except asyncio.CancelledError:
                pass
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
