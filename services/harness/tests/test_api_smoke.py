import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from harness.config import Settings
from harness.main import create_app
from test_smoke_graph import RecordingBrowserAdapter, RecordingInferenceAdapter, RecordingScraperAdapter, RecordingSearchAdapter, RecordingVectorAdapter, kb_hit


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
        inference_embedding_num_threads=8,
        inference_connect_timeout_ms=2000,
        inference_read_timeout_ms=120000,
        inference_write_timeout_ms=10000,
        inference_pool_timeout_ms=2000,
        inference_max_retries=1,
        inference_retry_backoff_ms=250,
        inference_keep_alive="24h",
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
        postgres_host="postgres.test",
        postgres_port=5432,
        postgres_db="harness-test",
        postgres_user="harness-test",
        postgres_password="test-password",
        postgres_sslmode="disable",
        postgres_connect_timeout_ms=5000,
        postgres_pool_min_size=1,
        postgres_pool_max_size=2,
        postgres_pool_timeout_ms=5000,
        postgres_application_name="agent-harness-test",
        qdrant_base_url="http://qdrant.test",
        qdrant_api_key="test-qdrant-key",
        qdrant_collection="harness_test",
        qdrant_distance="Cosine",
        qdrant_connect_timeout_ms=2000,
        qdrant_read_timeout_ms=15000,
        qdrant_write_timeout_ms=10000,
        qdrant_pool_timeout_ms=2000,
        qdrant_max_retries=0,
        qdrant_retry_backoff_ms=0,
        rag_max_source_chars=200000,
        rag_chunk_chars=1200,
        rag_chunk_overlap_chars=150,
        rag_max_chunks=128,
        rag_scrape_timeout_ms=30000,
        rag_browser_timeout_ms=30000,
        rag_browser_wait_after_load_ms=1000,
        smoke_rag_limit=5,
        smoke_rag_score_threshold=0.45,
        langfuse_base_url="",
        langfuse_public_key="",
        langfuse_secret_key="",
        langfuse_emit_timeout_ms=1000,
        smoke_max_loops=0,
        runs_max_concurrent=2,
        runs_default_max_steps=24,
        runs_default_wall_clock_ms=600000,
        runs_max_steps_cap=40,
        runs_wall_clock_cap_ms=1800000,
    )


class MemoryCheckpointerResources:
    def __init__(self):
        self.saver = InMemorySaver()

    async def aclose(self):
        return None


async def memory_checkpointer_factory(settings):
    return MemoryCheckpointerResources()


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), checkpointer_factory=memory_checkpointer_factory)) as test_client:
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
    assert ready.json()["postgres_checkpointer"] == "configured"
    assert ready.json()["vector_adapter"] == "configured_not_probed"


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
    assert len(payload["thread_id"]) == 36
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

def install_smoke_fakes(client, vector=None):
    search = RecordingSearchAdapter()
    scraper = RecordingScraperAdapter()
    browser = RecordingBrowserAdapter()
    inference = RecordingInferenceAdapter()
    vector = vector if vector is not None else RecordingVectorAdapter()
    client.app.state.search_adapter = search
    client.app.state.scraper_adapter = scraper
    client.app.state.browser_adapter = browser
    client.app.state.inference_adapter = inference
    client.app.state.vector_adapter = vector
    return search, scraper, browser, inference, vector


def test_agent_smoke_endpoint_executes_graph_and_propagates_ids(client):
    search, scraper, browser, inference, vector = install_smoke_fakes(client)
    response = client.post(
        "/v1/agent/smoke",
        headers={"X-Correlation-ID": "phase3-test-0001"},
        json={"query": "test query", "correlation_id": "phase3-test-0001", "thread_id": "phase3-test-thread"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["correlation_id"] == "phase3-test-0001"
    assert payload["thread_id"] == "phase3-test-thread"
    assert payload["source_adapter"] == "scrape"
    assert payload["research_queries"] == ["test query"]
    assert payload["planner_status"] == "model"
    assert payload["selected_urls"] == ["https://example.com/article"]
    assert payload["source_documents"][0]["adapter"] == "scrape"
    assert payload["synthesis"] == "Grounded smoke synthesis."
    assert payload["steps_used"] == 6
    assert search.requests[0].correlation_id == "phase3-test-0001"
    assert scraper.requests[0].correlation_id == "phase3-test-0001"
    assert inference.requests[0].correlation_id == "phase3-test-0001"
    assert browser.requests == []


def test_agent_smoke_endpoint_generates_thread_id_when_omitted(client):
    install_smoke_fakes(client)
    response = client.post(
        "/v1/agent/smoke",
        headers={"X-Correlation-ID": "phase3-test-0002"},
        json={"query": "test query", "correlation_id": "phase3-test-0002"},
    )
    assert response.status_code == 200
    assert len(response.json()["thread_id"]) == 36


@pytest.mark.parametrize(
    "body",
    [
        {"query": "test query", "correlation_id": "bad id"},
        {"query": "test query", "correlation_id": "phase3-test-0003", "thread_id": "bad id"},
        {"query": "test query", "correlation_id": "phase3-test-0003", "extra": True},
    ],
)
def test_agent_smoke_endpoint_rejects_invalid_schema(client, body):
    response = client.post("/v1/agent/smoke", headers={"X-Correlation-ID": "phase3-test-0003"}, json=body)
    assert response.status_code == 422


def test_agent_smoke_endpoint_rejects_mismatched_correlation_header_and_payload(client):
    response = client.post(
        "/v1/agent/smoke",
        headers={"X-Correlation-ID": "phase3-test-0004"},
        json={"query": "test query", "correlation_id": "phase3-test-0005"},
    )
    assert response.status_code == 400


def test_agent_smoke_endpoint_returns_rag_hits_and_kb_only_synthesis(client):
    hits = [
        kb_hit(point_id="11fe57c5-cdf3-5c65-8637-3238123ef707", score=0.81, text="Qdrant stores embeddings and supports semantic vector search.", metadata={"source": "phase2-verification", "topic": "vectors"}),
        kb_hit(point_id="e1193dbe-ef3c-5581-9155-30658d325c5a", score=0.7, text="PostgreSQL stores durable LangGraph checkpoints for the harness.", metadata={"source": "phase2-verification", "topic": "checkpointing"}),
    ]
    vector = RecordingVectorAdapter(hits=hits)
    empty_search = RecordingSearchAdapter(results=[])
    install_smoke_fakes(client, vector=vector)
    client.app.state.search_adapter = empty_search
    response = client.post(
        "/v1/agent/smoke",
        headers={"X-Correlation-ID": "phase3-test-rag01"},
        json={"query": "how do PostgreSQL and Qdrant split responsibilities", "correlation_id": "phase3-test-rag01", "thread_id": "phase3-test-ragth"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["rag_status"] == "ok"
    assert payload["rag_hit_count"] == 2
    assert payload["rag_hits"][0]["id"] == "11fe57c5-cdf3-5c65-8637-3238123ef707"
    assert payload["rag_hits"][0]["metadata"]["topic"] == "vectors"
    assert payload["synthesis"] == "Grounded smoke synthesis."
    search_errors = [error for error in payload["errors"] if error["node"] == "search_node"]
    assert len(search_errors) == 1
    assert search_errors[0]["recoverable"] is True
    nodes = [step["node"] for step in payload["step_trace"]]
    assert nodes == ["plan_node", "retrieve_node", "search_node", "evaluate_node", "synthesize_node", "success_node"]
