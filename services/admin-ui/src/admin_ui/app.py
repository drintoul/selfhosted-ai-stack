import re
import uuid
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from admin_ui.contracts import RagIngestRequest, RagQueryRequest, RunRequest, RunSubmitRequest, safe_run_id, safe_thread_id
from admin_ui.gateway_client import GatewayClientError, GatewayClientTimeout

router = APIRouter()


def rate_limit(request: Request) -> None:
    settings = request.app.state.settings
    key = request.client.host if request.client else "unknown"
    allowed, retry_after = request.app.state.rate_limiter.check(key)
    if not allowed:
        raise HTTPException(status_code=429, detail="rate limit exceeded", headers={"Retry-After": str(retry_after)})


def correlation_for(payload: BaseModel | None, request: Request) -> str:
    supplied = getattr(payload, "correlation_id", None) if payload is not None else None
    correlation_id = supplied or str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    return correlation_id


async def upstream_json(
    request: Request,
    method: str,
    path: str,
    payload: dict | None,
    correlation_id: str,
    expected_status: int = 200,
):
    client = request.app.state.gateway_client
    try:
        if method == "POST":
            response = await client.post(path, payload or {}, correlation_id=correlation_id)
        elif method == "GET":
            response = await client.get(path, correlation_id=correlation_id)
        else:
            response = await client.send(method, path, payload, correlation_id=correlation_id)
    except GatewayClientTimeout as exc:
        raise HTTPException(status_code=504, detail="gateway operation timed out") from exc
    except GatewayClientError as exc:
        raise HTTPException(status_code=502, detail="gateway operation unavailable") from exc
    if response.status_code != expected_status:
        if 400 <= response.status_code < 500:
            detail = "gateway operation failed"
            try:
                upstream_detail = response.json().get("detail")
                if isinstance(upstream_detail, str):
                    detail = upstream_detail
            except ValueError:
                pass
            headers = {}
            retry_after = response.headers.get("retry-after")
            if retry_after:
                headers["Retry-After"] = retry_after
            raise HTTPException(status_code=response.status_code, detail=detail, headers=headers or None)
        raise HTTPException(status_code=502, detail="gateway operation failed")
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="gateway returned malformed JSON") from exc


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/status")
async def status(request: Request):
    rate_limit(request)
    client = request.app.state.gateway_client
    correlation_id = correlation_for(None, request)
    result = {"status": "ok", "gateway": {"available": False}, "rag": {"available": False}}
    try:
        ready = await client.get("/readyz", correlation_id=correlation_id)
        result["gateway"] = {"available": ready.status_code == 200, "status_code": ready.status_code}
        if ready.status_code == 200:
            result["gateway"].update(ready.json())
    except (GatewayClientError, ValueError):
        result["gateway"] = {"available": False}
    try:
        rag = await client.get("/v1/rag/status", correlation_id=correlation_id)
        result["rag"] = {"available": rag.status_code == 200, "status_code": rag.status_code}
        if rag.status_code == 200:
            result["rag"].update(rag.json())
    except (GatewayClientError, ValueError):
        result["rag"] = {"available": False}
    if not result["gateway"]["available"]:
        result["status"] = "degraded"
    return result


@router.get("/api/observability/langfuse")
async def langfuse_status(request: Request):
    rate_limit(request)
    settings = request.app.state.settings
    internal = settings.admin_ui_langfuse_internal_url
    if not internal:
        return {"enabled": False, "available": False}
    result = {
        "enabled": True,
        "available": False,
        "external_url": settings.admin_ui_langfuse_external_url,
        "project_id": settings.admin_ui_langfuse_project_id,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.admin_ui_ready_timeout_ms / 1000) as client:
            response = await client.get(f"{internal}/api/public/health")
        if response.status_code == 200:
            body = response.json()
            result["available"] = body.get("status") == "OK"
            result["version"] = body.get("version", "")
    except (httpx.HTTPError, ValueError):
        result["available"] = False
    return result


@router.post("/api/run")
async def run(payload: RunRequest, request: Request):
    rate_limit(request)
    correlation_id = correlation_for(payload, request)
    body = payload.model_dump(mode="json", exclude_none=True)
    body["correlation_id"] = correlation_id
    return await upstream_json(request, "POST", "/v1/run", body, correlation_id)


@router.post("/api/runs")
async def create_run(payload: RunSubmitRequest, request: Request):
    rate_limit(request)
    correlation_id = correlation_for(payload, request)
    body = payload.model_dump(mode="json", exclude_none=True)
    body["correlation_id"] = correlation_id
    result = await upstream_json(request, "POST", "/v1/runs", body, correlation_id, expected_status=202)
    return JSONResponse(content=result, status_code=202)


@router.get("/api/runs/{run_id}")
async def get_run(run_id: str, request: Request):
    rate_limit(request)
    if not safe_run_id(run_id):
        raise HTTPException(status_code=422, detail="run ID format is invalid")
    correlation_id = correlation_for(None, request)
    return await upstream_json(request, "GET", f"/v1/runs/{run_id}", None, correlation_id)


@router.post("/api/rag/ingest")
async def rag_ingest(payload: RagIngestRequest, request: Request):
    rate_limit(request)
    correlation_id = correlation_for(payload, request)
    body = payload.model_dump(mode="json", exclude_none=True)
    body["correlation_id"] = correlation_id
    return await upstream_json(request, "POST", "/v1/rag/ingest", body, correlation_id)


@router.post("/api/rag/query")
async def rag_query(payload: RagQueryRequest, request: Request):
    rate_limit(request)
    correlation_id = correlation_for(payload, request)
    body = payload.model_dump(mode="json", exclude_none=True)
    body["correlation_id"] = correlation_id
    return await upstream_json(request, "POST", "/v1/rag/query", body, correlation_id)


@router.post("/api/rag/answer")
async def rag_answer(payload: RagQueryRequest, request: Request):
    rate_limit(request)
    correlation_id = correlation_for(payload, request)
    body = payload.model_dump(mode="json", exclude_none=True)
    body["correlation_id"] = correlation_id
    return await upstream_json(request, "POST", "/v1/rag/answer", body, correlation_id)


@router.get("/api/rag/status")
async def rag_status(request: Request, collection: str | None = None):
    rate_limit(request)
    if collection is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,127}", collection):
        raise HTTPException(status_code=422, detail="collection name format is invalid")
    correlation_id = correlation_for(None, request)
    path = "/v1/rag/status" + (f"?collection={collection}" if collection else "")
    return await upstream_json(request, "GET", path, None, correlation_id)


@router.get("/api/checkpoints/{thread_id}")
async def checkpoint(thread_id: str, request: Request):
    rate_limit(request)
    if not safe_thread_id(thread_id):
        raise HTTPException(status_code=422, detail="thread ID format is invalid")
    correlation_id = correlation_for(None, request)
    client = request.app.state.gateway_client
    try:
        response = await client.checkpoint(thread_id, correlation_id=correlation_id)
    except GatewayClientTimeout as exc:
        raise HTTPException(status_code=504, detail="gateway operation timed out") from exc
    except GatewayClientError as exc:
        raise HTTPException(status_code=502, detail="gateway operation unavailable") from exc
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail="gateway operation failed")
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="gateway returned malformed JSON") from exc


@router.get("/api/audit/events")
async def audit_events(
    request: Request,
    limit: int = Query(default=10, ge=1, le=100),
    event_type: str | None = Query(default=None, min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$"),
    thread_id: str | None = Query(default=None, min_length=8, max_length=128),
    correlation_id: str | None = Query(default=None, min_length=1, max_length=128),
):
    rate_limit(request)
    upstream_correlation_id = correlation_for(None, request)
    params = {"limit": limit, "event_type": event_type, "thread_id": thread_id, "correlation_id": correlation_id}
    query = urlencode({key: value for key, value in params.items() if value is not None})
    return await upstream_json(request, "GET", "/v1/audit/events?" + query, None, upstream_correlation_id)

_SOURCE_ID_RE_BFF = re.compile(r"^[0-9a-fA-F-]{32,36}$")


def _check_bff_source_id(source_id: str) -> None:
    if not _SOURCE_ID_RE_BFF.fullmatch(source_id):
        raise HTTPException(status_code=422, detail="source id format is invalid")


@router.post("/api/rag/sources")
async def create_rag_source(request: Request):
    rate_limit(request)
    correlation_id = correlation_for(None, request)
    body = await request.json()
    return await upstream_json(request, "POST", "/v1/rag/sources", body, correlation_id)


@router.get("/api/rag/sources")
async def list_rag_sources(request: Request):
    rate_limit(request)
    correlation_id = correlation_for(None, request)
    return await upstream_json(request, "GET", "/v1/rag/sources", None, correlation_id)


@router.delete("/api/rag/sources/{source_id}")
async def delete_rag_source(source_id: str, request: Request):
    rate_limit(request)
    _check_bff_source_id(source_id)
    correlation_id = correlation_for(None, request)
    return await upstream_json(request, "DELETE", f"/v1/rag/sources/{source_id}", None, correlation_id)


@router.patch("/api/rag/sources/{source_id}")
async def update_rag_source(source_id: str, request: Request):
    rate_limit(request)
    _check_bff_source_id(source_id)
    correlation_id = correlation_for(None, request)
    body = await request.json()
    return await upstream_json(request, "PATCH", f"/v1/rag/sources/{source_id}", body, correlation_id)


@router.post("/api/rag/sources/{source_id}/ingest")
async def ingest_rag_source(source_id: str, request: Request):
    rate_limit(request)
    _check_bff_source_id(source_id)
    correlation_id = correlation_for(None, request)
    return await upstream_json(request, "POST", f"/v1/rag/sources/{source_id}/ingest", {}, correlation_id)

@router.get("/api/rag/collections")
async def list_rag_collections(request: Request):
    rate_limit(request)
    correlation_id = correlation_for(None, request)
    return await upstream_json(request, "GET", "/v1/rag/collections", None, correlation_id)
