import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from admin_ui.config import Settings
from admin_ui.gateway_client import GatewayClientTimeout
from admin_ui.main import create_app

API_KEY = "test-admin-gateway-key-012345678901234567890123"


def make_settings(*, rate_limit=50, max_request_bytes=16384, **extra):
    return Settings(
        admin_ui_host="127.0.0.1",
        admin_ui_container_port=8000,
        admin_ui_log_level="INFO",
        admin_ui_gateway_base_url="http://gateway.test",
        admin_ui_gateway_api_key=API_KEY,
        admin_ui_gateway_correlation_id_header="X-Correlation-ID",
        admin_ui_max_request_bytes=max_request_bytes,
        admin_ui_rate_limit_requests=rate_limit,
        admin_ui_rate_limit_window_seconds=60,
        admin_ui_gateway_connect_timeout_ms=100,
        admin_ui_gateway_read_timeout_ms=1000,
        admin_ui_gateway_write_timeout_ms=100,
        admin_ui_gateway_pool_timeout_ms=100,
        admin_ui_ready_timeout_ms=100,
        **extra,
    )


class FakeGatewayClient:
    def __init__(self, responses=None, error=None):
        self.requests = []
        self.responses = responses or {}
        self.error = error
        self.closed = False

    async def aclose(self):
        self.closed = True

    async def get(self, path, *, correlation_id):
        self.requests.append(("GET", path, None, correlation_id))
        if self.error:
            raise self.error
        return self.responses.get(("GET", path), httpx.Response(200, json={"status": "ok"}))

    async def post(self, path, payload, *, correlation_id):
        self.requests.append(("POST", path, payload, correlation_id))
        if self.error:
            raise self.error
        return self.responses.get(("POST", path), httpx.Response(200, json={"status": "ok", "correlation_id": correlation_id}))

    async def checkpoint(self, thread_id, *, correlation_id):
        return await self.get(f"/v1/agent/checkpoints/{thread_id}", correlation_id=correlation_id)


def client_with(fake, **kwargs):
    settings = make_settings(**kwargs)
    app = create_app(settings, gateway_client_factory=lambda _settings: fake)
    return TestClient(app)


def test_healthz_is_unauthenticated_and_security_headers_present():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["content-security-policy"].startswith("default-src 'self'")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "x-correlation-id" in response.headers


def test_run_proxy_contract_injects_correlation_and_uses_server_side_key_only():
    correlation = "corr-admin-0001"
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        response = client.post("/api/run", json={"query": "test query", "thread_id": "thread-admin-0001", "correlation_id": correlation})
    assert response.status_code == 200
    method, path, payload, upstream_correlation = fake.requests[0]
    assert (method, path) == ("POST", "/v1/run")
    assert payload == {"query": "test query", "thread_id": "thread-admin-0001", "correlation_id": correlation}
    assert upstream_correlation == correlation
    assert API_KEY not in response.text


def test_run_proxy_generates_missing_correlation():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        response = client.post("/api/run", json={"query": "test query"})
    assert response.status_code == 200
    _, _, payload, upstream_correlation = fake.requests[0]
    assert payload["correlation_id"] == upstream_correlation
    assert len(upstream_correlation) == 36


def test_async_run_creation_proxy_contract():
    correlation = "corr-admin-async-0001"
    accepted = httpx.Response(202, json={"status": "running", "run_id": "123e4567-e89b-42d3-a456-426614174000", "correlation_id": correlation, "thread_id": "thread-admin-0001"})
    fake = FakeGatewayClient(responses={("POST", "/v1/runs"): accepted})
    with client_with(fake) as client:
        response = client.post(
            "/api/runs",
            json={"query": "test query", "thread_id": "thread-admin-0001", "correlation_id": correlation, "options": {"max_loops": 2}},
        )
    assert response.status_code == 202
    assert response.json()["run_id"] == "123e4567-e89b-42d3-a456-426614174000"
    method, path, payload, upstream_correlation = fake.requests[0]
    assert (method, path) == ("POST", "/v1/runs")
    assert payload == {"query": "test query", "thread_id": "thread-admin-0001", "correlation_id": correlation, "options": {"max_loops": 2}}
    assert upstream_correlation == correlation
    assert API_KEY not in response.text


def test_async_run_options_are_validated_before_proxying():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        unknown = client.post("/api/runs", json={"query": "test", "options": {"depth": 2}})
        out_of_range = client.post("/api/runs", json={"query": "test", "options": {"max_loops": 5}})
    assert unknown.status_code == 422
    assert out_of_range.status_code == 422
    assert fake.requests == []


def test_async_run_status_proxy_contract_and_run_id_validation():
    run_id = "123e4567-e89b-42d3-a456-426614174000"
    status_body = {"status": "running", "run_id": run_id, "correlation_id": "corr-admin-async-0001", "thread_id": "thread-admin-0001", "step_trace": []}
    fake = FakeGatewayClient(responses={("GET", f"/v1/runs/{run_id}"): httpx.Response(200, json=status_body)})
    with client_with(fake) as client:
        valid = client.get(f"/api/runs/{run_id}")
        invalid = client.get("/api/runs/bad%20run")
        non_hex = client.get("/api/runs/" + "z" * 36)
    assert valid.status_code == 200
    assert valid.json() == status_body
    assert invalid.status_code == 422
    assert non_hex.status_code == 422
    assert len(fake.requests) == 1
    method, path, payload, upstream_correlation = fake.requests[0]
    assert (method, path, payload) == ("GET", f"/v1/runs/{run_id}", None)
    assert len(upstream_correlation) == 36


def test_async_run_upstream_errors_are_sanitized():
    bad_create = httpx.Response(500, text="secret create detail")
    fake = FakeGatewayClient(responses={("POST", "/v1/runs"): bad_create})
    with client_with(fake) as client:
        response = client.post("/api/runs", json={"query": "test"})
    assert response.status_code == 502
    assert response.json() == {"detail": "gateway operation failed"}
    assert "secret create detail" not in response.text

    bad_status = httpx.Response(500, text="secret status detail")
    fake = FakeGatewayClient(responses={("GET", "/v1/runs/123e4567-e89b-42d3-a456-426614174000"): bad_status})
    with client_with(fake) as client:
        response = client.get("/api/runs/123e4567-e89b-42d3-a456-426614174000")
    assert response.status_code == 502
    assert response.json() == {"detail": "gateway operation failed"}
    assert "secret status detail" not in response.text


def test_upstream_429_is_passed_through_with_retry_after():
    rate_limited = httpx.Response(429, json={"detail": "rate limit exceeded"}, headers={"Retry-After": "42"})
    fake = FakeGatewayClient(responses={("GET", "/v1/runs/123e4567-e89b-42d3-a456-426614174000"): rate_limited})
    with client_with(fake) as client:
        response = client.get("/api/runs/123e4567-e89b-42d3-a456-426614174000")
    assert response.status_code == 429
    assert response.json() == {"detail": "rate limit exceeded"}
    assert response.headers["Retry-After"] == "42"


def test_rag_proxy_contracts():
    correlation = "corr-rag-admin-1"
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        ingest = client.post("/api/rag/ingest", json={"text": "document", "thread_id": "thread-rag-0001", "correlation_id": correlation})
        query = client.post("/api/rag/query", json={"query": "document", "limit": 3, "correlation_id": correlation})
        status = client.get("/api/rag/status")
    assert ingest.status_code == query.status_code == status.status_code == 200
    assert fake.requests[0][1] == "/v1/rag/ingest"
    assert fake.requests[0][2]["correlation_id"] == correlation
    assert fake.requests[1][1] == "/v1/rag/query"
    assert fake.requests[1][2] == {"query": "document", "limit": 3, "correlation_id": correlation}
    assert fake.requests[2][:2] == ("GET", "/v1/rag/status")


def test_ingest_requires_exactly_one_source():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        both = client.post("/api/rag/ingest", json={"text": "x", "source_url": "https://example.com"})
        neither = client.post("/api/rag/ingest", json={})
    assert both.status_code == 422
    assert neither.status_code == 422
    assert fake.requests == []


def test_checkpoint_proxy_contract_and_thread_validation():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        valid = client.get("/api/checkpoints/thread-checkpoint-1")
        invalid = client.get("/api/checkpoints/bad%20thread")
    assert valid.status_code == 200
    assert invalid.status_code == 422
    assert fake.requests[0][:2] == ("GET", "/v1/agent/checkpoints/thread-checkpoint-1")


def test_upstream_errors_are_sanitized_and_timeout_maps_to_504():
    bad = httpx.Response(500, text="secret upstream detail")
    fake = FakeGatewayClient(responses={("POST", "/v1/run"): bad})
    with client_with(fake) as client:
        response = client.post("/api/run", json={"query": "test"})
    assert response.status_code == 502
    assert response.json() == {"detail": "gateway operation failed"}
    assert "secret upstream detail" not in response.text

    timeout_fake = FakeGatewayClient(error=GatewayClientTimeout("timeout"))
    with client_with(timeout_fake) as client:
        response = client.post("/api/run", json={"query": "test"})
    assert response.status_code == 504


def test_rate_limit_and_size_limit():
    fake = FakeGatewayClient()
    with client_with(fake, rate_limit=1) as client:
        first = client.post("/api/run", json={"query": "one"})
        second = client.post("/api/run", json={"query": "two"})
    assert first.status_code == 200
    assert second.status_code == 429

    fake = FakeGatewayClient()
    with client_with(fake, max_request_bytes=1024) as client:
        response = client.post("/api/run", content="x" * 2048, headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_static_assets_do_not_embed_gateway_secret():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        index = client.get("/")
        script = client.get("/static/app.js")
    assert index.status_code == script.status_code == 200
    assert API_KEY not in index.text
    assert API_KEY not in script.text
    assert "GATEWAY_API_KEY" not in index.text + script.text


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("admin_ui_gateway_api_key", "short"),
        ("admin_ui_host", "not-an-ip"),
        ("admin_ui_gateway_base_url", "http://user:pass@gateway.test"),
        ("admin_ui_max_request_bytes", 100),
        ("admin_ui_rate_limit_requests", 0),
        ("admin_ui_ready_timeout_ms", 0),
    ],
)
def test_invalid_required_settings_fail_fast(field, value):
    values = make_settings().model_dump()
    values[field] = value
    with pytest.raises(ValidationError):
        Settings(**values)



def test_audit_events_proxy_contract():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        response = client.get("/api/audit/events?limit=5&event_type=rag_query")
        filtered = client.get("/api/audit/events?limit=5&correlation_id=audit-filter-0001")
    assert response.status_code == 200
    assert filtered.status_code == 200
    assert fake.requests[0][:2] == ("GET", "/v1/audit/events?limit=5&event_type=rag_query")
    assert fake.requests[1][:2] == ("GET", "/v1/audit/events?limit=5&correlation_id=audit-filter-0001")



def test_static_assets_include_operator_guidance_and_compact_layout():
    with client_with(FakeGatewayClient()) as client:
        index = client.get("/")
        script = client.get("/static/app.js")
        styles = client.get("/static/styles.css")
    assert index.status_code == script.status_code == styles.status_code == 200
    assert "How to Use This Console" in index.text
    assert '<details class="quick-guide">' in index.text
    assert "this guide is static" in index.text
    assert "Provide EITHER Text OR Source URL (not both)." in index.text
    assert "deduplicated_count: 1" in index.text
    assert "step_trace" in index.text
    assert "source_url" in index.text and "content_hash" in index.text
    assert "/healthz" in index.text and "/readyz" in index.text
    assert "status-pills" in index.text + script.text
    assert "ingest-source-warning" in index.text + script.text
    assert "data-expand-target" in index.text + script.text
    assert 'data-empty-hide hidden>' in index.text
    assert "copyBadge" in script.text
    assert "run-operation" in index.text
    assert "ingest-operation" in index.text
    assert "search-operation" in index.text
    assert "Extraction preview" in index.text
    assert "Research plan" in index.text
    assert "Source documents" in index.text
    assert "renderResearchPlan" in script.text
    assert "renderSourceDocuments" in script.text
    assert "source-document" in script.text
    assert "hit-accordion" in script.text
    assert "audit-accordion" in script.text
    assert "beginOperation" in script.text
    assert "tabDataLoaded" in script.text
    assert "run-graph" in index.text
    assert "run-kb" in index.text
    assert "Local knowledge base" in index.text
    assert "renderWorkflowGraph" in script.text
    assert "renderRagHits" in script.text
    assert "WORKFLOW_NODES" in script.text
    assert "evaluate_node" in script.text
    assert "Evidence evaluations" in index.text
    assert "renderEvaluations" in script.text
    assert "loop_count" in script.text
    assert "/api/runs" in script.text
    assert "RUN_POLL_INTERVAL_MS" in script.text
    assert "setTimeout(()=>pollRunStatus" in script.text
    assert ".workflow-graph" in styles.text
    assert ".wf-node.skipped" in styles.text
    assert ".wf-node.running" in styles.text
    assert ".wf-repeat" in styles.text
    assert ".wf-loop" in styles.text
    assert "overflow-x:hidden" in styles.text.replace(" ", "")
    assert "max-height:48vh" in styles.text
    assert "flex:0 0 auto" in styles.text
    assert ".accordion>summary" in styles.text


def test_langfuse_status_disabled_when_unconfigured():
    fake = FakeGatewayClient()
    with client_with(fake) as client:
        response = client.get("/api/observability/langfuse")
    assert response.status_code == 200
    assert response.json() == {"enabled": False, "available": False}


def test_langfuse_status_configured_shape():
    fake = FakeGatewayClient()
    with client_with(
        fake,
        admin_ui_langfuse_internal_url="http://langfuse-edge:3000",
        admin_ui_langfuse_external_url="http://10.10.10.227:18083",
        admin_ui_langfuse_project_id="agent-stack-project",
    ) as client:
        response = client.get("/api/observability/langfuse")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    # no real langfuse server in tests — availability is false but shape is stable
    assert body["available"] is False
    assert body["external_url"] == "http://10.10.10.227:18083"
    assert body["project_id"] == "agent-stack-project"
