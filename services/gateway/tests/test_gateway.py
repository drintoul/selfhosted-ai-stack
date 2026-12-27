import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.config import Settings
from gateway.harness_client import HarnessClientError, HarnessClientTimeout
from gateway.main import create_app

API_KEY = "test-gateway-key-012345678901234567890123"
AUTH = {"Authorization": f"Bearer {API_KEY}"}


def make_settings(*, rate_limit=10, max_request_bytes=16384) -> Settings:
    return Settings(
        gateway_host="127.0.0.1",
        gateway_container_port=8000,
        gateway_log_level="INFO",
        gateway_api_key=API_KEY,
        gateway_harness_base_url="http://harness.test",
        gateway_harness_correlation_id_header="X-Correlation-ID",
        gateway_allowed_origins="",
        gateway_max_request_bytes=max_request_bytes,
        gateway_rate_limit_requests=rate_limit,
        gateway_rate_limit_window_seconds=60,
        gateway_harness_connect_timeout_ms=2000,
        gateway_harness_read_timeout_ms=180000,
        gateway_harness_write_timeout_ms=10000,
        gateway_harness_pool_timeout_ms=2000,
        gateway_ready_timeout_ms=2000,
    )


def smoke_result(correlation_id="corr-test-0001", thread_id="thread-test-0001"):
    return {
        "status": "ok",
        "query": "test query",
        "correlation_id": correlation_id,
        "thread_id": thread_id,
        "selected_url": "https://example.com/article",
        "source_adapter": "scrape",
        "synthesis": "Grounded smoke synthesis.",
        "errors": [],
        "step_trace": [{"node": "success_node", "status": "completed", "detail": "terminal success"}],
        "steps_used": 3,
        "search_result_count": 1,
        "extracted_content_chars": 24,
        "extracted_content_preview": "Grounded source content.",
    }


class FakeHarnessClient:
    def __init__(self, *, health_status=200, run_status=200, run_body=None, error=None):
        self.health_status = health_status
        self.run_status = run_status
        self.run_body = run_body
        self.error = error
        self.run_requests = []
        self.closed = False

    async def aclose(self):
        self.closed = True

    async def health(self):
        if self.error:
            raise self.error
        body = {"status": "ok"} if self.health_status == 200 else {"status": "bad"}
        return httpx.Response(self.health_status, json=body)

    async def run_smoke(self, payload, *, correlation_id):
        if self.error:
            raise self.error
        self.run_requests.append((payload, correlation_id))
        body = self.run_body if self.run_body is not None else smoke_result(correlation_id=correlation_id)
        return httpx.Response(self.run_status, json=body)


def make_client(fake=None, **settings_overrides):
    fake = fake or FakeHarnessClient()
    settings = make_settings(**settings_overrides)
    app = create_app(settings, harness_client_factory=lambda _settings: fake)
    return TestClient(app), fake


def test_healthz_is_unauthenticated():
    client, _ = make_client()
    with client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_success_and_failure():
    client, _ = make_client()
    with client:
        assert client.get("/readyz").status_code == 200

    failing, _ = make_client(FakeHarnessClient(health_status=500))
    with failing:
        response = failing.get("/readyz")
    assert response.status_code == 503


def test_missing_malformed_and_invalid_bearer_token_are_rejected():
    client, _ = make_client()
    body = {"query": "test query"}
    with client:
        assert client.post("/v1/run", json=body).status_code == 401
        assert client.post("/v1/run", json=body, headers={"Authorization": "Token abc"}).status_code == 401
        assert client.post("/v1/run", json=body, headers={"Authorization": "Bearer wrong-token"}).status_code == 401


def test_schema_validation_failure_returns_422():
    client, fake = make_client()
    with client:
        response = client.post("/v1/run", json={"query": "", "unexpected": True}, headers=AUTH)
    assert response.status_code == 422
    assert fake.run_requests == []


def test_happy_path_forwards_query_thread_and_correlation():
    client, fake = make_client()
    with client:
        response = client.post(
            "/v1/run",
            json={"query": "test query", "thread_id": "thread-test-0001", "correlation_id": "corr-test-0001"},
            headers=AUTH,
        )
    assert response.status_code == 200
    payload, correlation_id = fake.run_requests[0]
    assert payload == {"query": "test query", "correlation_id": "corr-test-0001", "thread_id": "thread-test-0001"}
    assert correlation_id == "corr-test-0001"
    assert response.json()["correlation_id"] == "corr-test-0001"
    assert response.json()["thread_id"] == "thread-test-0001"
    assert response.headers["X-Correlation-ID"] == "corr-test-0001"


def test_omitted_ids_generate_uuid_correlation_and_omit_thread_upstream():
    client, fake = make_client()
    with client:
        response = client.post("/v1/run", json={"query": "test query"}, headers=AUTH)
    assert response.status_code == 200
    payload, correlation_id = fake.run_requests[0]
    uuid.UUID(payload["correlation_id"])
    assert "thread_id" not in payload
    assert correlation_id == payload["correlation_id"]
    assert response.headers["X-Correlation-ID"] == payload["correlation_id"]


def test_rate_limit_rejection_returns_429():
    client, _ = make_client(rate_limit=2)
    with client:
        first = client.post("/v1/run", json={"query": "test query"}, headers=AUTH)
        second = client.post("/v1/run", json={"query": "test query"}, headers=AUTH)
        third = client.post("/v1/run", json={"query": "test query"}, headers=AUTH)
    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert "Retry-After" in third.headers


def test_oversized_request_is_rejected_before_schema_parsing():
    client, fake = make_client(max_request_bytes=1024)
    oversized = json.dumps({"query": "x" * 2000}).encode()
    with client:
        response = client.post("/v1/run", content=oversized, headers={**AUTH, "Content-Type": "application/json"})
    assert response.status_code == 413
    assert fake.run_requests == []


def test_upstream_timeout_and_transport_failure_are_sanitized():
    timeout_client, _ = make_client(FakeHarnessClient(error=HarnessClientTimeout("timeout")))
    with timeout_client:
        assert timeout_client.post("/v1/run", json={"query": "test query"}, headers=AUTH).status_code == 504

    failing_client, _ = make_client(FakeHarnessClient(error=HarnessClientError("transport")))
    with failing_client:
        assert failing_client.post("/v1/run", json={"query": "test query"}, headers=AUTH).status_code == 502


def test_unexpected_upstream_status_and_malformed_result_are_rejected():
    status_client, _ = make_client(FakeHarnessClient(run_status=500))
    with status_client:
        assert status_client.post("/v1/run", json={"query": "test query"}, headers=AUTH).status_code == 502

    malformed_client, _ = make_client(FakeHarnessClient(run_body={"status": "ok"}))
    with malformed_client:
        assert malformed_client.post("/v1/run", json={"query": "test query"}, headers=AUTH).status_code == 502


def test_mismatched_upstream_correlation_is_rejected():
    client, _ = make_client(FakeHarnessClient(run_body=smoke_result(correlation_id="different-0001")))
    with client:
        response = client.post("/v1/run", json={"query": "test query", "correlation_id": "corr-test-0001"}, headers=AUTH)
    assert response.status_code == 502
