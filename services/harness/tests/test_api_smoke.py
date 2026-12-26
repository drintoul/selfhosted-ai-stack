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
        inference_base_url="http://ollama.test",
        inference_router_model="test-router-model",
        inference_synthesizer_model="test-synthesizer-model",
        inference_embeddings_model="test-embeddings-model",
        inference_connect_timeout_ms=2000,
        inference_read_timeout_ms=120000,
        inference_write_timeout_ms=10000,
        inference_pool_timeout_ms=2000,
        inference_max_retries=1,
        inference_retry_backoff_ms=250,
        searxng_base_url="http://searxng.test",
        searxng_connect_timeout_ms=2000,
        searxng_read_timeout_ms=15000,
        searxng_write_timeout_ms=5000,
        searxng_pool_timeout_ms=2000,
        searxng_max_retries=1,
        searxng_retry_backoff_ms=250,
        firecrawl_base_url="http://firecrawl.test",
        firecrawl_token="test-token",
        firecrawl_connect_timeout_ms=2000,
        firecrawl_read_timeout_ms=60000,
        firecrawl_write_timeout_ms=10000,
        firecrawl_pool_timeout_ms=2000,
        firecrawl_max_retries=1,
        firecrawl_retry_backoff_ms=250,
        firecrawl_crawl_poll_interval_ms=1000,
        playwright_base_url="http://playwright.test",
        playwright_connect_timeout_ms=2000,
        playwright_read_timeout_ms=70000,
        playwright_write_timeout_ms=10000,
        playwright_pool_timeout_ms=2000,
        playwright_max_retries=1,
        playwright_retry_backoff_ms=250,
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
    assert ready.json()["smoke_graph"] == "compiled"
    assert ready.json()["inference_adapter"] == "configured_not_probed"
    assert ready.json()["search_adapter"] == "configured_not_probed"
    assert ready.json()["scraper_adapter"] == "configured_not_probed"
    assert ready.json()["browser_adapter"] == "configured_not_probed"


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
