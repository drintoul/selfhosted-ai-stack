import json
import logging
import re
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from langchain_core.messages import HumanMessage

from harness.agents.graph import build_harness_graph
from harness.agents.smoke_graph import build_smoke_graph
from harness.agents.smoke_state import SmokeInvokeRequest, SmokeRunOutput, SmokeRunStatusResponse, SmokeRunSubmitRequest, SmokeRunSubmitResponse
from harness.agents.state import AgentInvokeRequest, AgentInvokeResponse
from harness.contracts.v1.audit import AuditEventsResponse
from harness.logging import current_correlation_id
from harness.policy.budgets import BudgetExceeded, ExecutionBudget
from harness.policy.tools import ToolNotAllowedError
from harness.contracts.v1.rag import (
    CheckpointAuditResponse,
    RagAnswerRequest,
    RagAnswerResponse,
    RagDeleteRequest,
    RagDeleteResponse,
    RagIngestRequest,
    RagIngestResponse,
    RagQueryRequest,
    RagQueryResponse,
    RagStatusResponse,
)
from harness.persistence.audit import query_audit_events, write_audit_event
from harness.rag.pipeline import RagPipelineError, answer_documents, collection_status, delete_documents, ingest_document, query_documents
from harness.rag.sources import SourceRegistryError, add_source, delete_source, ingest_source, list_sources, update_source
from harness.smoke import run_smoke

logger = logging.getLogger(__name__)


def canonical_correlation_id(payload_correlation_id: str | None) -> str:
    correlation_id = current_correlation_id()
    if payload_correlation_id is not None and payload_correlation_id != correlation_id:
        raise HTTPException(status_code=400, detail="correlation ID header and payload must match")
    return payload_correlation_id or correlation_id


def rag_http_error(exc: RagPipelineError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def record_audit_event(request: Request, *, event_type: str, correlation_id: str, thread_id: str | None, status: str, metadata: dict) -> None:
    pool = getattr(request.app.state, "postgres_pool", None)
    if pool is None:
        return
    try:
        await write_audit_event(
            pool,
            event_type=event_type,
            correlation_id=correlation_id,
            thread_id=thread_id,
            status=status,
            metadata=metadata,
        )
    except Exception:
        logger.warning("audit event write failed", extra={"structured_fields": {"event_type": event_type}})
router = APIRouter()
_SAFE_PATH_THREAD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request) -> dict[str, object]:
    settings = request.app.state.settings
    probe_budget = ExecutionBudget(
        max_steps=settings.policy_max_steps,
        wall_clock_timeout_ms=settings.policy_wall_clock_timeout_ms,
        crawl_cap=settings.policy_crawl_cap,
    )
    build_harness_graph(probe_budget, checkpointer=request.app.state.checkpointer)
    build_smoke_graph(
        budget=probe_budget,
        search_adapter=request.app.state.search_adapter,
        scraper_adapter=request.app.state.scraper_adapter,
        browser_adapter=request.app.state.browser_adapter,
        inference_adapter=request.app.state.inference_adapter,
        vector_adapter=request.app.state.vector_adapter,
        checkpointer=request.app.state.checkpointer,
    )
    return {
        "status": "ready",
        "graph": "compiled",
        "smoke_graph": "compiled",
        "inference_adapter": "configured_not_probed",
        "search_adapter": "configured_not_probed",
        "scraper_adapter": "configured_not_probed",
        "browser_adapter": "configured_not_probed",
        "postgres_checkpointer": "configured",
        "vector_adapter": "configured_not_probed",
    }


@router.post("/v1/agent/invoke", response_model=AgentInvokeResponse)
async def invoke_agent(payload: AgentInvokeRequest, request: Request) -> AgentInvokeResponse:
    settings = request.app.state.settings
    budget = ExecutionBudget(
        max_steps=settings.policy_max_steps,
        wall_clock_timeout_ms=settings.policy_wall_clock_timeout_ms,
        crawl_cap=settings.policy_crawl_cap,
    )
    graph = build_harness_graph(budget, checkpointer=request.app.state.checkpointer)
    initial_state = {
        "messages": [HumanMessage(content=payload.input)],
        "requested_tools": payload.requested_tools,
        "steps_used": 0,
    }
    try:
        thread_id = payload.thread_id or str(uuid.uuid4())
        result = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": thread_id}})
    except ToolNotAllowedError as exc:
        logger.info("tool rejected", extra={"structured_fields": {"reason": str(exc)}})
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except BudgetExceeded as exc:
        logger.info("budget exceeded", extra={"structured_fields": {"reason": str(exc)}})
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    final_message = result["messages"][-1]
    return AgentInvokeResponse(
        status="ok",
        correlation_id=current_correlation_id(),
        thread_id=thread_id,
        steps_used=result["steps_used"],
        output=str(final_message.content),
        tools_used=[],
    )

@router.post("/v1/agent/smoke", response_model=SmokeRunOutput)
async def invoke_smoke_graph(payload: SmokeInvokeRequest, request: Request) -> SmokeRunOutput:
    settings = request.app.state.settings
    if current_correlation_id() != payload.correlation_id:
        raise HTTPException(status_code=400, detail="correlation ID header and payload must match")
    thread_id = payload.thread_id or str(uuid.uuid4())
    emitter = getattr(request.app.state, "langfuse_emitter", None)
    if emitter is not None and emitter.enabled:
        emitter.emit_trace(trace_id=payload.correlation_id, name="agent-smoke", input_text=payload.query, metadata={"thread_id": thread_id, "sync": True})
    result = await run_smoke(
        query=payload.query,
        correlation_id=payload.correlation_id,
        thread_id=thread_id,
        settings=settings,
        collection=payload.collection,
        search_adapter=request.app.state.search_adapter,
        scraper_adapter=request.app.state.scraper_adapter,
        browser_adapter=request.app.state.browser_adapter,
        inference_adapter=request.app.state.inference_adapter,
        vector_adapter=request.app.state.vector_adapter,
        checkpointer=request.app.state.checkpointer,
    )
    if emitter is not None and emitter.enabled:
        emitter.emit_trace(
            trace_id=payload.correlation_id,
            name="agent-smoke",
            output_text=result.synthesis or "",
            metadata={"status": result.status, "steps_used": result.steps_used, "loop_count": result.loop_count, "sync": True},
        )
    await record_audit_event(
        request,
        event_type="agent_smoke",
        correlation_id=payload.correlation_id,
        thread_id=thread_id,
        status=result.status,
        metadata={
            "source_adapter": result.source_adapter,
            "steps_used": result.steps_used,
            "search_result_count": result.search_result_count,
            "research_query_count": len(result.research_queries),
            "source_count": len(result.source_documents),
        },
    )
    return result





_SAFE_PATH_RUN_ID = re.compile(r"^[0-9a-fA-F-]{32,36}$")


@router.post("/v1/agent/runs", response_model=SmokeRunSubmitResponse, status_code=202)
async def submit_agent_run(payload: SmokeRunSubmitRequest, request: Request) -> SmokeRunSubmitResponse:
    if current_correlation_id() != payload.correlation_id:
        raise HTTPException(status_code=400, detail="correlation ID header and payload must match")
    registry = getattr(request.app.state, "run_registry", None)
    if registry is None:
        raise HTTPException(status_code=503, detail="run registry is unavailable")
    try:
        run_id, thread_id = await registry.submit(payload)
    except Exception as exc:
        logger.warning("run submission failed", extra={"structured_fields": {"reason": str(exc)[:200]}})
        raise HTTPException(status_code=503, detail="run submission failed") from exc
    await record_audit_event(
        request,
        event_type="agent_run_submit",
        correlation_id=payload.correlation_id,
        thread_id=thread_id,
        status="running",
        metadata={"run_id": run_id},
    )
    return SmokeRunSubmitResponse(status="running", run_id=run_id, correlation_id=payload.correlation_id, thread_id=thread_id)


@router.get("/v1/agent/runs/{run_id}", response_model=SmokeRunStatusResponse)
async def agent_run_status(run_id: str, request: Request) -> SmokeRunStatusResponse:
    if not _SAFE_PATH_RUN_ID.fullmatch(run_id):
        raise HTTPException(status_code=422, detail="run ID format is invalid")
    registry = getattr(request.app.state, "run_registry", None)
    if registry is None:
        raise HTTPException(status_code=503, detail="run registry is unavailable")
    try:
        row = await registry.load_run(run_id)
    except Exception as exc:
        logger.warning("run status query failed")
        raise HTTPException(status_code=503, detail="run status query failed") from exc
    if row is None:
        raise HTTPException(status_code=404, detail="run not found")

    result_payload = row.get("result")
    if isinstance(result_payload, str):
        try:
            result_payload = json.loads(result_payload)
        except json.JSONDecodeError:
            result_payload = None
    result = SmokeRunOutput.model_validate(result_payload) if isinstance(result_payload, dict) else None

    progress = row.get("progress") or {}
    if isinstance(progress, str):
        try:
            progress = json.loads(progress)
        except json.JSONDecodeError:
            progress = {}
    step_trace_source = result.step_trace if result is not None else list(progress.get("step_trace") or [])
    return SmokeRunStatusResponse(
        status=row["status"],
        run_id=str(row["run_id"]),
        correlation_id=str(row["correlation_id"]),
        thread_id=str(row["thread_id"]),
        created_at=str(row.get("created_at") or ""),
        started_at=row.get("started_at"),
        finished_at=row.get("finished_at"),
        step_trace=step_trace_source,
        result=result,
        error=row.get("error"),
    )


@router.post("/v1/rag/ingest", response_model=RagIngestResponse)
async def rag_ingest(payload: RagIngestRequest, request: Request) -> RagIngestResponse:
    correlation_id = canonical_correlation_id(payload.correlation_id)
    try:
        result = await ingest_document(
            payload,
            settings=request.app.state.settings,
            scraper_adapter=request.app.state.scraper_adapter,
            browser_adapter=request.app.state.browser_adapter,
            vector_adapter=request.app.state.vector_adapter,
            correlation_id=correlation_id,
        )
    except RagPipelineError as exc:
        await record_audit_event(
            request,
            event_type="rag_ingest",
            correlation_id=correlation_id,
            thread_id=payload.thread_id,
            status="error",
            metadata={"source_type": "url" if payload.source_url else "text"},
        )
        raise rag_http_error(exc) from exc
    await record_audit_event(
        request,
        event_type="rag_ingest",
        correlation_id=correlation_id,
        thread_id=result.thread_id,
        status=result.status,
        metadata={"source_type": result.source_type, "content_hash": result.content_hash, "chunks": result.input_chunk_count, "upserted": result.upserted_count, "deduplicated": result.deduplicated_count, "overwritten": result.overwritten_count},
    )
    return result


@router.post("/v1/rag/query", response_model=RagQueryResponse)
async def rag_query(payload: RagQueryRequest, request: Request) -> RagQueryResponse:
    correlation_id = canonical_correlation_id(payload.correlation_id)
    try:
        result = await query_documents(payload, vector_adapter=request.app.state.vector_adapter, correlation_id=correlation_id)
    except RagPipelineError as exc:
        await record_audit_event(
            request,
            event_type="rag_query",
            correlation_id=correlation_id,
            thread_id=None,
            status="error",
            metadata={"limit": payload.limit},
        )
        raise rag_http_error(exc) from exc
    await record_audit_event(
        request,
        event_type="rag_query",
        correlation_id=correlation_id,
        thread_id=None,
        status=result.status,
        metadata={"limit": payload.limit, "hit_count": len(result.hits), "score_threshold": payload.score_threshold},
    )
    return result


@router.post("/v1/rag/answer", response_model=RagAnswerResponse)
async def rag_answer(payload: RagAnswerRequest, request: Request) -> RagAnswerResponse:
    correlation_id = canonical_correlation_id(payload.correlation_id)
    try:
        result = await answer_documents(
            payload,
            vector_adapter=request.app.state.vector_adapter,
            inference_adapter=request.app.state.inference_adapter,
            correlation_id=correlation_id,
        )
    except RagPipelineError as exc:
        await record_audit_event(
            request,
            event_type="rag_answer",
            correlation_id=correlation_id,
            thread_id=None,
            status="error",
            metadata={"limit": payload.limit},
        )
        raise rag_http_error(exc) from exc
    await record_audit_event(
        request,
        event_type="rag_answer",
        correlation_id=correlation_id,
        thread_id=None,
        status=result.status,
        metadata={"limit": payload.limit, "hit_count": len(result.hits)},
    )
    return result


@router.post("/v1/rag/delete", response_model=RagDeleteResponse)
async def rag_delete(payload: RagDeleteRequest, request: Request) -> RagDeleteResponse:
    correlation_id = canonical_correlation_id(payload.correlation_id)
    try:
        result = await delete_documents(payload, vector_adapter=request.app.state.vector_adapter, correlation_id=correlation_id)
    except RagPipelineError as exc:
        await record_audit_event(
            request,
            event_type="rag_delete",
            correlation_id=correlation_id,
            thread_id=payload.thread_id,
            status="error",
            metadata={"selectors": sorted(key for key, value in payload.model_dump().items() if key in {"content_hash", "thread_id", "source_url"} and value is not None)},
        )
        raise rag_http_error(exc) from exc
    await record_audit_event(
        request,
        event_type="rag_delete",
        correlation_id=correlation_id,
        thread_id=payload.thread_id,
        status=result.status,
        metadata={"selectors": [name for name, value in (("content_hash", payload.content_hash), ("thread_id", payload.thread_id), ("source_url", payload.source_url)) if value is not None]},
    )
    return result


@router.get("/v1/rag/status", response_model=RagStatusResponse)
async def rag_status(request: Request, collection: str | None = Query(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")) -> RagStatusResponse:
    try:
        return await collection_status(vector_adapter=request.app.state.vector_adapter, correlation_id=current_correlation_id(), collection=collection)
    except RagPipelineError as exc:
        raise rag_http_error(exc) from exc


@router.get("/v1/audit/events", response_model=AuditEventsResponse)
async def audit_events(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    event_type: str | None = Query(default=None, min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$"),
    thread_id: str | None = Query(default=None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$"),
    correlation_id: str | None = Query(default=None, min_length=1, max_length=128),
) -> AuditEventsResponse:
    pool = getattr(request.app.state, "postgres_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="audit storage is unavailable")
    try:
        rows = await query_audit_events(pool, limit=limit, event_type=event_type, thread_id=thread_id, correlation_id=correlation_id)
    except Exception as exc:
        logger.warning("audit event query failed")
        raise HTTPException(status_code=503, detail="audit event query failed") from exc
    return AuditEventsResponse(status="ok", correlation_id=current_correlation_id(), events=rows)


async def _checkpoint_count(connection, table: str, thread_id: str) -> int:
    cursor = await connection.execute(f"select count(*)::int as count from {table} where thread_id = %s", (thread_id,))
    row = await cursor.fetchone()
    return int((row or {}).get("count") or 0)


@router.get("/v1/agent/checkpoints/{thread_id}", response_model=CheckpointAuditResponse)
async def checkpoint_audit(thread_id: str, request: Request) -> CheckpointAuditResponse:
    if not _SAFE_PATH_THREAD_ID.fullmatch(thread_id):
        raise HTTPException(status_code=422, detail="thread ID format is invalid")
    pool = getattr(request.app.state, "postgres_pool", None)
    if pool is None:
        raise HTTPException(status_code=503, detail="checkpoint audit storage is unavailable")
    try:
        async with pool.connection() as connection:
            checkpoint_count = await _checkpoint_count(connection, "checkpoints", thread_id)
            write_count = await _checkpoint_count(connection, "checkpoint_writes", thread_id)
            blob_count = await _checkpoint_count(connection, "checkpoint_blobs", thread_id)
            cursor = await connection.execute(
                "select checkpoint_id from checkpoints where thread_id = %s order by checkpoint_id desc limit 1",
                (thread_id,),
            )
            latest = await cursor.fetchone()
            cursor = await connection.execute(
                "select coalesce(array_agg(distinct checkpoint_ns), '{}'::text[]) as namespaces from checkpoints where thread_id = %s",
                (thread_id,),
            )
            namespaces_row = await cursor.fetchone()
            cursor = await connection.execute(
                "select coalesce(array_agg(distinct channel), '{}'::text[]) as channels from checkpoint_blobs where thread_id = %s",
                (thread_id,),
            )
            channels_row = await cursor.fetchone()
    except Exception as exc:
        logger.warning("checkpoint audit query failed", extra={"structured_fields": {"thread_id": thread_id}})
        raise HTTPException(status_code=503, detail="checkpoint audit query failed") from exc

    return CheckpointAuditResponse(
        status="ok",
        thread_id=thread_id,
        checkpoint_count=checkpoint_count,
        write_count=write_count,
        blob_count=blob_count,
        checkpoint_namespaces=list((namespaces_row or {}).get("namespaces") or []),
        latest_checkpoint_id=(latest or {}).get("checkpoint_id"),
        channels=list((channels_row or {}).get("channels") or []),
        correlation_id=current_correlation_id(),
    )

_SAFE_PATH_SOURCE_ID = re.compile(r"^[0-9a-fA-F-]{32,36}$")


def _source_error(exc: SourceRegistryError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _require_source_id(source_id: str) -> None:
    if not _SAFE_PATH_SOURCE_ID.fullmatch(source_id):
        raise HTTPException(status_code=422, detail="source id format is invalid")


async def _ingest_fn_factory(request: Request):
    settings = request.app.state.settings
    scraper = request.app.state.scraper_adapter
    browser = request.app.state.browser_adapter
    vector = request.app.state.vector_adapter

    async def ingest_fn(payload, collection, url):
        correlation_id = canonical_correlation_id(None)
        return await ingest_document(
            payload,
            settings=settings,
            scraper_adapter=scraper,
            browser_adapter=browser,
            vector_adapter=vector,
            correlation_id=correlation_id,
            replace_existing_source=True,
        )

    return ingest_fn


@router.post("/v1/rag/sources", status_code=201)
async def create_rag_source(payload: dict, request: Request):
    pool = request.app.state.postgres_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="source registry storage unavailable")
    try:
        result = await add_source(
            pool,
            url=str(payload.get("url") or ""),
            collection=str(payload.get("collection") or request.app.state.settings.qdrant_collection),
            title=str(payload.get("title") or ""),
            tags=payload.get("tags") if isinstance(payload.get("tags"), list) else [],
            refresh_interval_hours=payload.get("refresh_interval_hours"),
        )
    except SourceRegistryError as exc:
        raise _source_error(exc) from exc
    correlation_id = canonical_correlation_id(None)
    await record_audit_event(request, event_type="rag_source_add", correlation_id=correlation_id, thread_id=None, status="ok", metadata={"url": result["url"][:200], "collection": result["collection"]})
    return result


@router.get("/v1/rag/sources")
async def list_rag_sources(request: Request):
    pool = request.app.state.postgres_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="source registry storage unavailable")
    return {"sources": await list_sources(pool)}


@router.delete("/v1/rag/sources/{source_id}", status_code=200)
async def delete_rag_source(source_id: str, request: Request):
    _require_source_id(source_id)
    pool = request.app.state.postgres_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="source registry storage unavailable")
    removed = await delete_source(pool, source_id)
    if not removed:
        raise HTTPException(status_code=404, detail="source not found")
    return {"status": "ok", "deleted": True}


@router.patch("/v1/rag/sources/{source_id}")
async def update_rag_source(source_id: str, payload: dict, request: Request):
    _require_source_id(source_id)
    pool = request.app.state.postgres_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="source registry storage unavailable")
    kwargs = {}
    if "collection" in payload:
        kwargs["collection"] = str(payload["collection"])
    if "title" in payload:
        kwargs["title"] = str(payload["title"])
    if "tags" in payload and isinstance(payload["tags"], list):
        kwargs["tags"] = payload["tags"]
    if "refresh_interval_hours" in payload:
        kwargs["refresh_interval_hours"] = payload["refresh_interval_hours"]
    try:
        result = await update_source(pool, source_id, **kwargs)
    except SourceRegistryError as exc:
        raise _source_error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="source not found")
    return result


@router.post("/v1/rag/sources/{source_id}/ingest")
async def ingest_rag_source(source_id: str, request: Request):
    _require_source_id(source_id)
    pool = request.app.state.postgres_pool
    if pool is None:
        raise HTTPException(status_code=503, detail="source registry storage unavailable")
    try:
        result = await ingest_source(pool, source_id, ingest_fn=await _ingest_fn_factory(request))
    except SourceRegistryError as exc:
        raise _source_error(exc) from exc
    correlation_id = canonical_correlation_id(None)
    await record_audit_event(request, event_type="rag_source_ingest", correlation_id=correlation_id, thread_id=None, status="ok", metadata={"source_id": source_id, "chunks": result.get("last_ingest_chunks")})
    return result

@router.get("/v1/rag/collections")
async def list_rag_collections(request: Request):
    correlation_id = canonical_correlation_id(None)
    try:
        names = await request.app.state.vector_adapter.list_collections(correlation_id=correlation_id)
    except AdapterError as exc:
        raise rag_http_error(RagPipelineError("rag collection listing failed")) from exc
    return {"collections": sorted(names)}
