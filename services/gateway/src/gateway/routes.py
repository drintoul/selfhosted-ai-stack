import hashlib
import logging
import uuid

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from gateway.auth import authenticate_bearer
from gateway.contracts import RunRequest, RunResponse
from gateway.harness_client import HarnessClientError, HarnessClientTimeout

logger = logging.getLogger(__name__)
router = APIRouter()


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
