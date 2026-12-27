import json

import pytest
from starlette.testclient import TestClient

from mcp_server.app import create_app
from mcp_server.harness_client import HarnessClientError, HarnessClientTimeout
from tests.helpers import HarnessStub, ResponseStub, VALID_API_KEY, make_settings

INITIALIZE_PAYLOAD = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "boundary-test", "version": "0.1.0"},
    },
}


def make_client(harness: HarnessStub | None = None, **overrides) -> TestClient:
    harness = harness or HarnessStub()
    settings = make_settings(**overrides)
    app = create_app(settings, harness_client_factory=lambda _settings: harness)
    return TestClient(app)


def auth_headers(**extra):
    headers = {
        "Authorization": f"Bearer {VALID_API_KEY}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    headers.update(extra)
    return headers


def test_healthz_is_unauthenticated():
    with make_client() as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_is_unauthenticated_and_checks_harness():
    harness = HarnessStub()
    with make_client(harness) as client:
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "harness": "ok"}
    assert harness.health_calls == 1


@pytest.mark.parametrize(
    ("harness", "expected_detail"),
    [
        (HarnessStub(health_exception=HarnessClientTimeout("internal detail")), "harness health check timed out"),
        (HarnessStub(health_exception=HarnessClientError("internal detail")), "harness unavailable"),
        (HarnessStub(health_response=ResponseStub(status_code=500)), "harness is not healthy"),
        (HarnessStub(health_response=ResponseStub(payload={"status": "broken"})), "harness is not healthy"),
        (HarnessStub(health_response=ResponseStub(malformed_json=True)), "harness health response is malformed"),
    ],
)
def test_readyz_returns_sanitized_503_for_harness_failures(harness, expected_detail):
    with make_client(harness) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"detail": expected_detail}
    assert "internal detail" not in response.text


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "Bearer",
        "Bearer ",
        f"bearer {VALID_API_KEY}",
        f"Bearer  {VALID_API_KEY}",
        "Basic dGVzdA==",
        "Bearer wrong-key-that-is-long-enough-to-test",
    ],
)
def test_missing_malformed_or_invalid_bearer_returns_401(authorization):
    with make_client() as client:
        headers = {"Accept": "application/json, text/event-stream"}
        if authorization is not None:
            headers["Authorization"] = authorization
        response = client.post("/mcp", json=INITIALIZE_PAYLOAD, headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "unauthorized"}
    assert response.headers["www-authenticate"] == "Bearer"


def test_valid_bearer_reaches_mcp_initialize():
    with make_client() as client:
        response = client.post("/mcp", json=INITIALIZE_PAYLOAD, headers=auth_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == 1
    assert body["result"]["serverInfo"] == {"name": "selfhosted-agent-stack", "version": "0.1.0"}
    assert "mcp-session-id" in response.headers


def test_invalid_host_is_rejected_by_transport_security():
    with make_client() as client:
        response = client.post("/mcp", json=INITIALIZE_PAYLOAD, headers=auth_headers(Host="evil.example"))
    assert response.status_code == 421


def test_disallowed_origin_is_rejected_by_transport_security():
    with make_client() as client:
        response = client.post(
            "/mcp",
            json=INITIALIZE_PAYLOAD,
            headers=auth_headers(Origin="https://evil.example"),
        )
    assert response.status_code == 403


def test_oversized_request_returns_413():
    oversized = b"x" * (65536 + 1)
    with make_client() as client:
        response = client.post("/mcp", content=oversized, headers=auth_headers())
    assert response.status_code == 413


def test_rate_limit_returns_429_after_configured_window_budget():
    with make_client(mcp_rate_limit_requests=1) as client:
        first = client.post("/mcp", json=INITIALIZE_PAYLOAD, headers=auth_headers())
        second = client.post("/mcp", json=INITIALIZE_PAYLOAD, headers=auth_headers())
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json() == {"detail": "rate limit exceeded"}
    assert "retry-after" in second.headers


def test_http_access_log_uses_canonical_tool_correlation_id(capfd):
    correlation_id = "corr-boundary-123456"
    harness = HarnessStub()
    with make_client(harness) as client:
        initialize = client.post("/mcp", json=INITIALIZE_PAYLOAD, headers=auth_headers())
        assert initialize.status_code == 200
        session_id = initialize.headers["mcp-session-id"]
        session_headers = auth_headers(
            **{
                "mcp-session-id": session_id,
                "MCP-Protocol-Version": "2025-03-26",
            }
        )
        initialized = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=session_headers,
        )
        assert initialized.status_code == 202
        call = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "run_agent_smoke",
                    "arguments": {"query": "boundary query", "correlation_id": correlation_id},
                },
            },
            headers=session_headers,
        )
        assert call.status_code == 200
        assert call.json()["result"]["structuredContent"]["correlation_id"] == correlation_id

    captured = capfd.readouterr()
    records = []
    for line in (captured.out + captured.err).splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("message") == "request completed" and record.get("route") == "/mcp":
            records.append(record)
    assert any(record.get("correlation_id") == correlation_id and record.get("status_code") == 200 for record in records)


def test_structured_access_logs_include_required_fields_without_secrets(capfd):
    with make_client() as client:
        response = client.post("/mcp", json=INITIALIZE_PAYLOAD, headers=auth_headers())
        assert response.status_code == 200
    captured = capfd.readouterr()
    log_output = captured.out + captured.err
    assert VALID_API_KEY not in log_output
    assert "authorization" not in log_output.lower()
    assert "bearer" not in log_output.lower()
    assert "clientInfo" not in log_output

    records = []
    for line in log_output.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("message") == "request completed" and record.get("route") == "/mcp":
            records.append(record)
    assert records
    record = records[-1]
    assert record["method"] == "POST"
    assert record["status_code"] == 200
    assert isinstance(record["latency_ms"], int | float)
    assert record["correlation_id"] != "-"
