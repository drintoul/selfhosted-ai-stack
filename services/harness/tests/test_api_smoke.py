import pytest
from fastapi.testclient import TestClient

from harness.config import Settings
from harness.main import create_app


def make_settings() -> Settings:
    return Settings(
        harness_host="127.0.0.1",
        harness_container_port=8000,
        harness_log_level="INFO",
        harness_correlation_id_header="X-Correlation-ID",
        policy_max_steps=12,
        policy_wall_clock_timeout_ms=120000,
        policy_crawl_cap=20,
    )


@pytest.fixture
def client():
    with TestClient(create_app(make_settings())) as test_client:
        yield test_client


def test_health_and_ready(client):
    assert client.get("/healthz").status_code == 200
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["graph"] == "compiled"


def test_agent_invoke_and_correlation_id(client):
    response = client.post(
        "/v1/agent/invoke",
        headers={"X-Correlation-ID": "phase0-test-0001"},
        json={"input": "verify graph", "requested_tools": []},
    )
    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "phase0-test-0001"
    payload = response.json()
    assert payload["correlation_id"] == "phase0-test-0001"
    assert payload["steps_used"] == 2
    assert payload["tools_used"] == []
    assert "verify graph" in payload["output"]


def test_agent_invoke_denies_tools_by_default(client):
    response = client.post(
        "/v1/agent/invoke",
        headers={"X-Correlation-ID": "phase0-test-0002"},
        json={"input": "search for something", "requested_tools": ["search"]},
    )
    assert response.status_code == 403
    assert "tools denied" in response.json()["detail"]
