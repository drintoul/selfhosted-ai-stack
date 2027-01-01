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
        gateway_read_rate_limit_requests=120,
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
        "research_queries": ["test query"],
        "planner_status": "model",
        "selected_url": "https://example.com/article",
        "selected_urls": ["https://example.com/article"],
        "source_documents": [
            {
                "index": 1,
                "url": "https://example.com/article",
                "title": "Example",
                "research_query": "test query",
                "adapter": "scrape",
                "chars": 24,
            }
        ],
        "source_adapter": "scrape",
        "synthesis": "Grounded smoke synthesis.",
        "errors": [],
        "step_trace": [{"node": "success_node", "status": "completed", "detail": "terminal success"}],
        "loop_count": 1,
        "evaluations": [
            {"loop": 0, "sufficient": True, "missing": "", "followup_queries": [], "outcome": "exit_sufficient"}
        ],
        "steps_used": 4,
        "search_result_count": 1,
        "extracted_content_chars": 24,
        "extracted_content_preview": "Grounded source content.",
    }


def rag_ingest_result(correlation_id):
    return {
        "status": "ok",
        "collection": "default_collection",
        "correlation_id": correlation_id,
        "thread_id": "rag-thread-0001",
        "source_type": "text",
        "source_url": None,
        "source_adapter": "none",
        "content_hash": "a" * 64,
        "input_chunk_count": 1,
        "upserted_count": 1,
        "deduplicated_count": 0,
        "overwritten_count": 0,
        "point_ids": [str(uuid.uuid4())],
        "ingested_at": "2026-12-28T00:00:00.000Z",
    }


def rag_query_result(correlation_id):
    return {
        "status": "ok",
        "collection": "default_collection",
        "correlation_id": correlation_id,
        "hits": [{"id": "point-1", "score": 0.91, "text": "chunk", "metadata": {"content_hash": "a" * 64}}],
    }


def rag_status_result(correlation_id):
    return {
        "status": "ok",
        "collection": "default_collection",
        "exists": True,
        "points_count": 3,
        "vector_size": 768,
        "distance": "Cosine",
        "correlation_id": correlation_id,
    }


def checkpoint_audit_result(correlation_id, thread_id="thread-test-0001"):
    return {
        "status": "ok",
        "thread_id": thread_id,
        "checkpoint_count": 6,
        "write_count": 25,
        "blob_count": 10,
        "checkpoint_namespaces": [""],
        "latest_checkpoint_id": "checkpoint-latest",
        "channels": ["step_trace", "synthesis"],
        "correlation_id": correlation_id,
    }


def run_submit_result(correlation_id, run_id="123e4567-e89b-42d3-a456-426614174000", thread_id="thread-test-0001"):
    return {"status": "running", "run_id": run_id, "correlation_id": correlation_id, "thread_id": thread_id}


def run_status_result(run_id="123e4567-e89b-42d3-a456-426614174000"):
    return {
        "status": "ok",
        "run_id": run_id,
        "correlation_id": "corr-test-0001",
        "thread_id": "thread-test-0001",
        "created_at": "2026-12-28T00:00:00.000Z",
        "started_at": "2026-12-28T00:00:01.000Z",
        "finished_at": "2026-12-28T00:00:05.000Z",
        "step_trace": [{"node": "success_node", "status": "completed", "detail": "terminal success"}],
        "result": smoke_result(),
        "error": None,
    }


class FakeHarnessClient:
    def __init__(self, *, health_status=200, run_status=200, run_body=None, error=None):
        self.health_status = health_status
        self.run_status = run_status
        self.run_body = run_body
        self.error = error
        self.run_requests = []
        self.post_requests = []
        self.get_requests = []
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

    async def post_json(self, path, payload, *, correlation_id):
        if self.error:
            raise self.error
        self.post_requests.append((path, payload, correlation_id))
        if path == "/v1/rag/ingest":
            body = rag_ingest_result(correlation_id)
        elif path == "/v1/rag/query":
            body = rag_query_result(correlation_id)
        elif path == "/v1/rag/delete":
            body = {"status": "ok", "collection": "default_collection", "correlation_id": correlation_id, "delete_status": "completed"}
        elif path == "/v1/agent/runs":
            return httpx.Response(202, json=run_submit_result(correlation_id, thread_id=payload.get("thread_id", "thread-test-0001")))
        else:
            body = {"unexpected": True}
        return httpx.Response(200, json=body)

    async def get_json(self, path, *, correlation_id):
        if self.error:
            raise self.error
        self.get_requests.append((path, correlation_id))
        if path.startswith("/v1/agent/runs/"):
            body = run_status_result(run_id=path.rsplit("/", 1)[-1])
        elif path == "/v1/rag/status":
            body = rag_status_result(correlation_id)
        elif path.startswith("/v1/agent/checkpoints/"):
            body = checkpoint_audit_result(correlation_id, thread_id=path.rsplit("/", 1)[-1])
        elif path.startswith("/v1/audit/events"):
            body = {"status": "ok", "correlation_id": correlation_id, "events": [{"id": "audit-1", "event_type": "rag_query", "correlation_id": "corr-audit-1", "thread_id": None, "status": "ok", "metadata": {"hit_count": 1}, "created_at": "2026-12-28T00:00:00Z"}]}
        else:
            body = {"unexpected": True}
        return httpx.Response(200, json=body)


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
    assert response.json()["research_queries"] == ["test query"]
    assert response.json()["selected_urls"] == ["https://example.com/article"]
    assert response.json()["source_documents"][0]["research_query"] == "test query"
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


def test_rag_routes_require_bearer_authentication():
    client, fake = make_client()
    with client:
        assert client.post("/v1/rag/ingest", json={"text": "alpha"}).status_code == 401
        assert client.post("/v1/rag/query", json={"query": "alpha"}).status_code == 401
        assert client.post("/v1/rag/delete", json={"content_hash": "a" * 64}).status_code == 401
        assert client.get("/v1/rag/status").status_code == 401
        assert client.get("/v1/agent/checkpoints/thread-test-0001").status_code == 401
    assert fake.post_requests == []
    assert fake.get_requests == []


def test_rag_ingest_forwards_exactly_one_source_and_correlation():
    client, fake = make_client()
    body = {
        "text": "alpha document",
        "thread_id": "rag-thread-0001",
        "correlation_id": "rag-corr-0001",
        "metadata": {"topic": "test"},
    }
    with client:
        response = client.post("/v1/rag/ingest", json=body, headers=AUTH)
    assert response.status_code == 200
    path, payload, correlation_id = fake.post_requests[0]
    assert path == "/v1/rag/ingest"
    assert payload["text"] == "alpha document"
    assert payload["thread_id"] == "rag-thread-0001"
    assert payload["correlation_id"] == "rag-corr-0001"
    assert payload["metadata"] == {"topic": "test"}
    assert correlation_id == "rag-corr-0001"
    assert response.json()["content_hash"] == "a" * 64


def test_rag_ingest_rejects_missing_or_duplicate_source_before_upstream():
    client, fake = make_client()
    with client:
        missing = client.post("/v1/rag/ingest", json={}, headers=AUTH)
        duplicate = client.post("/v1/rag/ingest", json={"text": "alpha", "source_url": "https://example.com"}, headers=AUTH)
    assert missing.status_code == 422
    assert duplicate.status_code == 422
    assert fake.post_requests == []


def test_rag_query_forwards_limit_threshold_and_generates_correlation():
    client, fake = make_client()
    with client:
        response = client.post(
            "/v1/rag/query",
            json={"query": "alpha", "limit": 3, "score_threshold": 0.5},
            headers=AUTH,
        )
    assert response.status_code == 200
    path, payload, correlation_id = fake.post_requests[0]
    assert path == "/v1/rag/query"
    assert payload["query"] == "alpha"
    assert payload["limit"] == 3
    assert payload["score_threshold"] == 0.5
    uuid.UUID(payload["correlation_id"])
    assert correlation_id == payload["correlation_id"]
    assert response.json()["hits"][0]["score"] == 0.91


def test_rag_delete_requires_selector_and_forwards_combined_selectors():
    client, fake = make_client()
    with client:
        invalid = client.post("/v1/rag/delete", json={}, headers=AUTH)
        valid = client.post(
            "/v1/rag/delete",
            json={"content_hash": "a" * 64, "thread_id": "rag-thread-0001", "correlation_id": "rag-corr-0002"},
            headers=AUTH,
        )
    assert invalid.status_code == 422
    assert valid.status_code == 200
    path, payload, correlation_id = fake.post_requests[0]
    assert path == "/v1/rag/delete"
    assert payload == {"content_hash": "a" * 64, "thread_id": "rag-thread-0001", "correlation_id": "rag-corr-0002"}
    assert correlation_id == "rag-corr-0002"
    assert valid.json()["delete_status"] == "completed"


def test_rag_status_proxy_uses_generated_correlation():
    client, fake = make_client()
    with client:
        response = client.get("/v1/rag/status", headers=AUTH)
    assert response.status_code == 200
    path, correlation_id = fake.get_requests[0]
    assert path == "/v1/rag/status"
    uuid.UUID(correlation_id)
    assert response.json()["points_count"] == 3
    assert response.json()["vector_size"] == 768


def test_checkpoint_audit_proxy_validates_and_forwards_thread_id():
    client, fake = make_client()
    with client:
        invalid = client.get("/v1/agent/checkpoints/bad%20id", headers=AUTH)
        valid = client.get("/v1/agent/checkpoints/thread-test-0001", headers=AUTH)
    assert invalid.status_code == 422
    assert valid.status_code == 200
    path, correlation_id = fake.get_requests[0]
    assert path == "/v1/agent/checkpoints/thread-test-0001"
    uuid.UUID(correlation_id)
    assert valid.json()["checkpoint_count"] == 6
    assert valid.json()["write_count"] == 25


def test_rag_upstream_timeout_and_malformed_response_are_sanitized():
    timeout_client, _ = make_client(FakeHarnessClient(error=HarnessClientTimeout("timeout")))
    with timeout_client:
        assert timeout_client.post("/v1/rag/query", json={"query": "alpha"}, headers=AUTH).status_code == 504

    class MalformedFake(FakeHarnessClient):
        async def post_json(self, path, payload, *, correlation_id):
            return httpx.Response(200, json={"status": "ok"})

    malformed_client, _ = make_client(MalformedFake())
    with malformed_client:
        assert malformed_client.post("/v1/rag/query", json={"query": "alpha"}, headers=AUTH).status_code == 502



def test_audit_events_proxy_forwards_filters():
    client, fake = make_client()
    with client:
        response = client.get("/v1/audit/events?limit=5&event_type=rag_query&thread_id=thread-test-0001&correlation_id=corr-audit-1", headers=AUTH)
    assert response.status_code == 200
    path, correlation = fake.get_requests[-1]
    assert path.startswith("/v1/audit/events?")
    assert "limit=5" in path and "event_type=rag_query" in path and "thread_id=thread-test-0001" in path and "correlation_id=corr-audit-1" in path
    assert response.json()["events"][0]["event_type"] == "rag_query"


def test_run_contract_accepts_loop_count_and_evaluations():
    client, _ = make_client()
    with client:
        response = client.post("/v1/run", json={"query": "test query", "correlation_id": "corr-test-0001"}, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["loop_count"] == 1
    assert response.json()["evaluations"][0]["outcome"] == "exit_sufficient"


def test_submit_run_requires_bearer_authentication():
    client, fake = make_client()
    with client:
        assert client.post("/v1/runs", json={"query": "test query"}).status_code == 401
        assert client.get("/v1/runs/123e4567-e89b-42d3-a456-426614174000").status_code == 401
    assert fake.post_requests == []
    assert fake.get_requests == []


def test_submit_run_happy_path_forwards_ids_options_and_returns_202():
    client, fake = make_client()
    body = {
        "query": "test query",
        "thread_id": "thread-test-0001",
        "correlation_id": "corr-test-0001",
        "options": {"max_loops": 2, "max_steps": 16, "wall_clock_timeout_ms": 60000},
    }
    with client:
        response = client.post("/v1/runs", json=body, headers=AUTH)
    assert response.status_code == 202
    path, payload, correlation_id = fake.post_requests[0]
    assert path == "/v1/agent/runs"
    assert payload == {
        "query": "test query",
        "correlation_id": "corr-test-0001",
        "thread_id": "thread-test-0001",
        "options": {"max_loops": 2, "max_steps": 16, "wall_clock_timeout_ms": 60000},
    }
    assert correlation_id == "corr-test-0001"
    assert response.json()["status"] == "running"
    assert response.json()["run_id"] == "123e4567-e89b-42d3-a456-426614174000"
    assert response.headers["X-Correlation-ID"] == "corr-test-0001"


def test_submit_run_generates_uuid_correlation_and_omits_absent_fields():
    client, fake = make_client()
    with client:
        response = client.post("/v1/runs", json={"query": "test query"}, headers=AUTH)
    assert response.status_code == 202
    path, payload, correlation_id = fake.post_requests[0]
    uuid.UUID(payload["correlation_id"])
    assert "thread_id" not in payload
    assert "options" not in payload
    assert correlation_id == payload["correlation_id"]
    assert response.headers["X-Correlation-ID"] == payload["correlation_id"]


def test_submit_run_schema_validation_failure_returns_422():
    client, fake = make_client()
    with client:
        empty_query = client.post("/v1/runs", json={"query": ""}, headers=AUTH)
        bad_options = client.post("/v1/runs", json={"query": "q", "options": {"max_loops": 5}}, headers=AUTH)
        extra_field = client.post("/v1/runs", json={"query": "q", "unexpected": True}, headers=AUTH)
    assert empty_query.status_code == 422
    assert bad_options.status_code == 422
    assert extra_field.status_code == 422
    assert fake.post_requests == []


def test_submit_run_is_rate_limited():
    client, _ = make_client(rate_limit=1)
    with client:
        first = client.post("/v1/runs", json={"query": "test query"}, headers=AUTH)
        second = client.post("/v1/runs", json={"query": "test query"}, headers=AUTH)
    assert first.status_code == 202
    assert second.status_code == 429
    assert "Retry-After" in second.headers


def test_read_endpoints_use_separate_rate_limit_bucket():
    client, fake = make_client(rate_limit=1)
    with client:
        first = client.post("/v1/runs", json={"query": "test query"}, headers=AUTH)
        second = client.post("/v1/runs", json={"query": "test query"}, headers=AUTH)
        assert first.status_code == 202
        assert second.status_code == 429
        for _ in range(5):
            read_response = client.get("/v1/runs/01234567-89ab-cdef-0123-456789abcdef", headers=AUTH)
            assert read_response.status_code != 429


def test_submit_run_upstream_errors_are_sanitized():
    timeout_client, _ = make_client(FakeHarnessClient(error=HarnessClientTimeout("timeout")))
    with timeout_client:
        assert timeout_client.post("/v1/runs", json={"query": "q"}, headers=AUTH).status_code == 504

    failing_client, _ = make_client(FakeHarnessClient(error=HarnessClientError("transport")))
    with failing_client:
        assert failing_client.post("/v1/runs", json={"query": "q"}, headers=AUTH).status_code == 502

    class MalformedFake(FakeHarnessClient):
        async def post_json(self, path, payload, *, correlation_id):
            return httpx.Response(202, json={"status": "running"})

    malformed_client, _ = make_client(MalformedFake())
    with malformed_client:
        assert malformed_client.post("/v1/runs", json={"query": "q"}, headers=AUTH).status_code == 502

    class WrongStatusFake(FakeHarnessClient):
        async def post_json(self, path, payload, *, correlation_id):
            return httpx.Response(200, json=run_submit_result(correlation_id))

    wrong_status_client, _ = make_client(WrongStatusFake())
    with wrong_status_client:
        assert wrong_status_client.post("/v1/runs", json={"query": "q"}, headers=AUTH).status_code == 502


def test_submit_run_mismatched_correlation_is_rejected():
    class MismatchFake(FakeHarnessClient):
        async def post_json(self, path, payload, *, correlation_id):
            return httpx.Response(202, json=run_submit_result("different-0001"))

    client, _ = make_client(MismatchFake())
    with client:
        response = client.post("/v1/runs", json={"query": "q", "correlation_id": "corr-test-0001"}, headers=AUTH)
    assert response.status_code == 502


def test_run_status_validates_run_id_format_before_upstream():
    client, fake = make_client()
    with client:
        invalid = client.get("/v1/runs/not-a-run-id", headers=AUTH)
        injected = client.get("/v1/runs/123e4567e89b42d3a45642661417400z", headers=AUTH)
        valid = client.get("/v1/runs/123e4567-e89b-42d3-a456-426614174000", headers=AUTH)
    assert invalid.status_code == 422
    assert injected.status_code == 422
    assert valid.status_code == 200
    assert len(fake.get_requests) == 1
    path, correlation_id = fake.get_requests[0]
    assert path == "/v1/agent/runs/123e4567-e89b-42d3-a456-426614174000"
    uuid.UUID(correlation_id)


def test_run_status_returns_full_status_response():
    client, _ = make_client()
    with client:
        response = client.get("/v1/runs/123e4567-e89b-42d3-a456-426614174000", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["run_id"] == "123e4567-e89b-42d3-a456-426614174000"
    assert body["result"]["loop_count"] == 1
    assert body["result"]["evaluations"][0]["sufficient"] is True
    assert body["step_trace"][0]["node"] == "success_node"
    uuid.UUID(response.headers["X-Correlation-ID"])


def test_run_status_upstream_errors_are_sanitized():
    timeout_client, _ = make_client(FakeHarnessClient(error=HarnessClientTimeout("timeout")))
    with timeout_client:
        assert timeout_client.get("/v1/runs/123e4567-e89b-42d3-a456-426614174000", headers=AUTH).status_code == 504

    failing_client, _ = make_client(FakeHarnessClient(error=HarnessClientError("transport")))
    with failing_client:
        assert failing_client.get("/v1/runs/123e4567-e89b-42d3-a456-426614174000", headers=AUTH).status_code == 502

    class MalformedFake(FakeHarnessClient):
        async def get_json(self, path, *, correlation_id):
            return httpx.Response(200, json={"status": "ok"})

    malformed_client, _ = make_client(MalformedFake())
    with malformed_client:
        assert malformed_client.get("/v1/runs/123e4567-e89b-42d3-a456-426614174000", headers=AUTH).status_code == 502

    class NotFoundFake(FakeHarnessClient):
        async def get_json(self, path, *, correlation_id):
            return httpx.Response(404, json={"detail": "run not found"})

    not_found_client, _ = make_client(NotFoundFake())
    with not_found_client:
        response = not_found_client.get("/v1/runs/123e4567-e89b-42d3-a456-426614174000", headers=AUTH)
    assert response.status_code == 502
    assert "run not found" not in response.text
