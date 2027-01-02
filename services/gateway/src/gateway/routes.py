import hashlib
import logging
import re
import uuid
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import ValidationError

from gateway.auth import authenticate_bearer
from gateway.contracts import (
    AuditEventsResponse,
    CheckpointAuditResponse,
    RagDeleteRequest,
    RagDeleteResponse,
    RagIngestRequest,
    RagIngestResponse,
    RagAnswerRequest,
    RagAnswerResponse,
    RagQueryRequest,
    RagSourceCreate,
    RagSourceDeleteResponse,
    RagSourceListResponse,
    RagSourceUpdate,
    RagQueryResponse,
    RagStatusResponse,
    RunRequest,
    RunResponse,
    RunStatusResponse,
    RunSubmitRequest,
    RunSubmitResponse,
)
from gateway.harness_client import HarnessClientError, HarnessClientTimeout

logger = logging.getLogger(__name__)
router = APIRouter()


_SAFE_PATH_THREAD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
_SAFE_PATH_RUN_ID = re.compile(r"^[0-9a-fA-F-]{32,36}$")


def _authorize(request: Request) -> str:
    settings = request.app.state.settings
    token = authenticate_bearer(request.headers.get("authorization"), settings.gateway_api_key)
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def authorize_and_rate_limit(request: Request) -> None:
    rate_key = _authorize(request)
    allowed, retry_after = request.app.state.rate_limiter.check(rate_key)
    if not allowed:
        raise HTTPException(status_code=429, detail="rate limit exceeded", headers={"Retry-After": str(retry_after)})


def authorize_and_read_rate_limit(request: Request) -> None:
    rate_key = _authorize(request)
    allowed, retry_after = request.app.state.read_rate_limiter.check(rate_key)
    if not allowed:
        raise HTTPException(status_code=429, detail="read rate limit exceeded", headers={"Retry-After": str(retry_after)})


def payload_with_correlation(payload, request: Request) -> tuple[dict, str]:
    correlation_id = payload.correlation_id or str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    upstream_payload = payload.model_dump(mode="json", exclude_none=True)
    upstream_payload["correlation_id"] = correlation_id
    return upstream_payload, correlation_id


async def validated_upstream_response(upstream, correlation_id: str, response_model, *, expected_status: int = 200, verify_correlation: bool = True):
    if upstream.status_code != expected_status:
        raise HTTPException(status_code=502, detail="harness operation failed")
    try:
        data = upstream.json()
        result = response_model.model_validate(data)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=502, detail="harness returned malformed operation result") from exc
    if verify_correlation and getattr(result, "correlation_id", correlation_id) != correlation_id:
        raise HTTPException(status_code=502, detail="harness returned mismatched correlation ID")
    return result


async def post_upstream_json(request: Request, path: str, payload: dict, correlation_id: str, response_model, *, expected_status: int = 200):
    client = request.app.state.harness_client
    try:
        upstream = await client.post_json(path, payload, correlation_id=correlation_id)
    except HarnessClientTimeout as exc:
        raise HTTPException(status_code=504, detail="harness operation timed out") from exc
    except HarnessClientError as exc:
        raise HTTPException(status_code=502, detail="harness operation unavailable") from exc
    return await validated_upstream_response(upstream, correlation_id, response_model, expected_status=expected_status)


async def get_upstream_json(request: Request, path: str, correlation_id: str, response_model, *, verify_correlation: bool = True):
    client = request.app.state.harness_client
    try:
        upstream = await client.get_json(path, correlation_id=correlation_id)
    except HarnessClientTimeout as exc:
        raise HTTPException(status_code=504, detail="harness operation timed out") from exc
    except HarnessClientError as exc:
        raise HTTPException(status_code=502, detail="harness operation unavailable") from exc
    return await validated_upstream_response(upstream, correlation_id, response_model, verify_correlation=verify_correlation)


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> dict[str, str]:
    client = request.app.state.harness_client
    try:
        response = await client.health()
    except HarnessClientTimeout as exc:
        raise HTTPException(status_code=503, detail="harness health check timed out") from exc
    except HarnessClientError as exc:
        raise HTTPException(status_code=503, detail="harness unavailable") from exc
    if response.status_code != 200:
        raise HTTPException(status_code=503, detail="harness is not healthy")
    try:
        data = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="harness health response is malformed") from exc
    if data.get("status") != "ok":
        raise HTTPException(status_code=503, detail="harness is not healthy")
    return {"status": "ready", "harness": "ok"}


@router.post("/v1/run", response_model=RunResponse)
async def run(payload: RunRequest, request: Request) -> RunResponse:
    settings = request.app.state.settings
    token = authenticate_bearer(request.headers.get("authorization"), settings.gateway_api_key)
    rate_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    allowed, retry_after = request.app.state.rate_limiter.check(rate_key)
    if not allowed:
        raise HTTPException(status_code=429, detail="rate limit exceeded", headers={"Retry-After": str(retry_after)})

    correlation_id = payload.correlation_id or str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    upstream_payload = {"query": payload.query, "correlation_id": correlation_id}
    if payload.thread_id is not None:
        upstream_payload["thread_id"] = payload.thread_id

    client = request.app.state.harness_client
    try:
        upstream = await client.run_smoke(upstream_payload, correlation_id=correlation_id)
    except HarnessClientTimeout as exc:
        raise HTTPException(status_code=504, detail="harness execution timed out") from exc
    except HarnessClientError as exc:
        raise HTTPException(status_code=502, detail="harness execution unavailable") from exc

    if upstream.status_code != 200:
        raise HTTPException(status_code=502, detail="harness execution failed")
    try:
        data = upstream.json()
        result = RunResponse.model_validate(data)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=502, detail="harness returned malformed execution result") from exc
    if result.correlation_id != correlation_id:
        raise HTTPException(status_code=502, detail="harness returned mismatched correlation ID")
    return result



@router.post("/v1/runs", response_model=RunSubmitResponse, status_code=202)
async def submit_run(payload: RunSubmitRequest, request: Request) -> RunSubmitResponse:
    authorize_and_rate_limit(request)
    correlation_id = payload.correlation_id or str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    upstream_payload: dict = {"query": payload.query, "correlation_id": correlation_id}
    if payload.thread_id is not None:
        upstream_payload["thread_id"] = payload.thread_id
    if payload.options is not None:
        upstream_payload["options"] = payload.options.model_dump(mode="json", exclude_none=True)
    return await post_upstream_json(request, "/v1/agent/runs", upstream_payload, correlation_id, RunSubmitResponse, expected_status=202)


@router.get("/v1/runs/{run_id}", response_model=RunStatusResponse)
async def run_status(run_id: str, request: Request) -> RunStatusResponse:
    authorize_and_read_rate_limit(request)
    if not _SAFE_PATH_RUN_ID.fullmatch(run_id):
        raise HTTPException(status_code=422, detail="run ID format is invalid")
    correlation_id = str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    return await get_upstream_json(request, f"/v1/agent/runs/{run_id}", correlation_id, RunStatusResponse, verify_correlation=False)


@router.post("/v1/rag/ingest", response_model=RagIngestResponse)
async def rag_ingest(payload: RagIngestRequest, request: Request) -> RagIngestResponse:
    authorize_and_rate_limit(request)
    upstream_payload, correlation_id = payload_with_correlation(payload, request)
    return await post_upstream_json(request, "/v1/rag/ingest", upstream_payload, correlation_id, RagIngestResponse)


@router.post("/v1/rag/query", response_model=RagQueryResponse)
async def rag_query(payload: RagQueryRequest, request: Request) -> RagQueryResponse:
    authorize_and_rate_limit(request)
    upstream_payload, correlation_id = payload_with_correlation(payload, request)
    return await post_upstream_json(request, "/v1/rag/query", upstream_payload, correlation_id, RagQueryResponse)


@router.post("/v1/rag/answer", response_model=RagAnswerResponse)
async def rag_answer(payload: RagAnswerRequest, request: Request) -> RagAnswerResponse:
    authorize_and_rate_limit(request)
    upstream_payload, correlation_id = payload_with_correlation(payload, request)
    return await post_upstream_json(request, "/v1/rag/answer", upstream_payload, correlation_id, RagAnswerResponse)


@router.post("/v1/rag/delete", response_model=RagDeleteResponse)
async def rag_delete(payload: RagDeleteRequest, request: Request) -> RagDeleteResponse:
    authorize_and_rate_limit(request)
    upstream_payload, correlation_id = payload_with_correlation(payload, request)
    return await post_upstream_json(request, "/v1/rag/delete", upstream_payload, correlation_id, RagDeleteResponse)


@router.get("/v1/rag/status", response_model=RagStatusResponse)
async def rag_status(request: Request, collection: str | None = Query(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")) -> RagStatusResponse:
    authorize_and_read_rate_limit(request)
    correlation_id = str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    path = "/v1/rag/status" if collection is None else f"/v1/rag/status?collection={collection}"
    return await get_upstream_json(request, path, correlation_id, RagStatusResponse)


@router.get("/v1/agent/checkpoints/{thread_id}", response_model=CheckpointAuditResponse)
async def checkpoint_audit(thread_id: str, request: Request) -> CheckpointAuditResponse:
    authorize_and_read_rate_limit(request)
    if not _SAFE_PATH_THREAD_ID.fullmatch(thread_id):
        raise HTTPException(status_code=422, detail="thread ID format is invalid")
    correlation_id = str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    return await get_upstream_json(request, f"/v1/agent/checkpoints/{thread_id}", correlation_id, CheckpointAuditResponse)


@router.get("/v1/audit/events", response_model=AuditEventsResponse)
async def audit_events(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    event_type: str | None = Query(default=None, min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$"),
    thread_id: str | None = Query(default=None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$"),
    correlation_id: str | None = Query(default=None, min_length=1, max_length=128),
) -> AuditEventsResponse:
    authorize_and_read_rate_limit(request)
    correlation = str(uuid.uuid4())
    request.state.correlation_id = correlation
    raw_params = {"limit": limit, "event_type": event_type, "thread_id": thread_id, "correlation_id": correlation_id}
    query = urlencode({key: value for key, value in raw_params.items() if value is not None})
    return await get_upstream_json(request, f"/v1/audit/events?{query}", correlation, AuditEventsResponse)

_SOURCE_ID_RE = re.compile(r"^[0-9a-fA-F-]{32,36}$")


def _check_source_id(source_id: str) -> None:
    if not _SOURCE_ID_RE.fullmatch(source_id):
        raise HTTPException(status_code=422, detail="source id format is invalid")


@router.post("/v1/rag/sources", status_code=201)
async def create_rag_source(payload: RagSourceCreate, request: Request):
    authorize_and_rate_limit(request)
    upstream_payload, correlation_id = payload_with_correlation(payload, request)
    upstream_payload.pop("correlation_id", None)
    client = request.app.state.harness_client
    try:
        upstream = await client.post_json("/v1/rag/sources", upstream_payload, correlation_id=correlation_id)
    except HarnessClientTimeout as exc:
        raise HTTPException(status_code=504, detail="harness operation timed out") from exc
    except HarnessClientError as exc:
        raise HTTPException(status_code=502, detail="harness operation unavailable") from exc
    if upstream.status_code not in (200, 201):
        try:
            detail = upstream.json().get("detail", "harness operation failed")
        except ValueError:
            detail = "harness operation failed"
        raise HTTPException(status_code=upstream.status_code if upstream.status_code in (404, 409, 422) else 502, detail=detail)
    return upstream.json()


@router.get("/v1/rag/sources")
async def list_rag_sources(request: Request):
    authorize_and_read_rate_limit(request)
    correlation_id = str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    client = request.app.state.harness_client
    try:
        upstream = await client.get_json("/v1/rag/sources", correlation_id=correlation_id)
    except (HarnessClientTimeout, HarnessClientError) as exc:
        raise HTTPException(status_code=502, detail="harness operation unavailable") from exc
    if upstream.status_code != 200:
        raise HTTPException(status_code=502, detail="harness operation failed")
    return upstream.json()


def _validate_source_id(source_id: str) -> None:
    if not _SOURCE_ID_RE.fullmatch(source_id):
        raise HTTPException(status_code=422, detail="source id format is invalid")


async def _source_action(request: Request, method: str, path: str, payload: dict | None = None, expected: int = 200):
    correlation_id = str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    client = request.app.state.harness_client
    try:
        if method == "DELETE":
            upstream = await client.delete_json(path, correlation_id=correlation_id)
        elif method == "PATCH":
            upstream = await client.patch_json(path, payload or {}, correlation_id=correlation_id)
        else:
            upstream = await client.post_json(path, payload or {}, correlation_id=correlation_id)
    except (HarnessClientTimeout, HarnessClientError) as exc:
        raise HTTPException(status_code=502, detail="harness operation unavailable") from exc
    if upstream.status_code != expected:
        try:
            detail = upstream.json().get("detail", "harness operation failed")
        except ValueError:
            detail = "harness operation failed"
        raise HTTPException(status_code=upstream.status_code if upstream.status_code in (404, 409, 422) else 502, detail=detail)
    return upstream.json()


@router.delete("/v1/rag/sources/{source_id}")
async def delete_rag_source(source_id: str, request: Request):
    authorize_and_rate_limit(request)
    _validate_source_id(source_id)
    return await _source_action(request, "DELETE", f"/v1/rag/sources/{source_id}")


@router.patch("/v1/rag/sources/{source_id}")
async def update_rag_source(source_id: str, payload: RagSourceUpdate, request: Request):
    authorize_and_rate_limit(request)
    _validate_source_id(source_id)
    body = payload.model_dump(mode="json", exclude_none=True)
    body.pop("correlation_id", None)
    # allow clearing the schedule explicitly
    if payload.refresh_interval_hours is None and "refresh_interval_hours" in (payload.model_fields_set or set()):
        body["refresh_interval_hours"] = None
    return await _source_action(request, "PATCH", f"/v1/rag/sources/{source_id}", body)


@router.post("/v1/rag/sources/{source_id}/ingest")
async def ingest_rag_source(source_id: str, request: Request):
    authorize_and_rate_limit(request)
    _validate_source_id(source_id)
    return await _source_action(request, "POST", f"/v1/rag/sources/{source_id}/ingest", {})

@router.get("/v1/rag/collections")
async def list_rag_collections(request: Request):
    authorize_and_read_rate_limit(request)
    correlation_id = str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    client = request.app.state.harness_client
    try:
        upstream = await client.get_json("/v1/rag/collections", correlation_id=correlation_id)
    except (HarnessClientTimeout, HarnessClientError) as exc:
        raise HTTPException(status_code=502, detail="harness operation unavailable") from exc
    if upstream.status_code != 200:
        raise HTTPException(status_code=502, detail="harness operation failed")
    return upstream.json()
