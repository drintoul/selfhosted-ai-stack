from test_api_smoke import client  # noqa: F401 - pytest fixture reuse
from test_rag_pipeline import COLLECTION, FakeVectorAdapter


def install_vector_fake(client):
    vector = FakeVectorAdapter()
    client.app.state.vector_adapter = vector
    return vector


def test_rag_ingest_endpoint_success_and_repeat_deduplication(client):
    vector = install_vector_fake(client)
    body = {
        "text": "Alpha beta gamma.",
        "thread_id": "rag-api-thread",
        "correlation_id": "rag-api-0001",
        "metadata": {"topic": "test"},
    }
    first = client.post("/v1/rag/ingest", headers={"X-Correlation-ID": "rag-api-0001"}, json=body)
    assert first.status_code == 200
    first_payload = first.json()
    assert first_payload["status"] == "ok"
    assert first_payload["upserted_count"] >= 1
    assert first_payload["correlation_id"] == "rag-api-0001"

    second = client.post("/v1/rag/ingest", headers={"X-Correlation-ID": "rag-api-0001"}, json=body)
    assert second.status_code == 200
    second_payload = second.json()
    assert second_payload["point_ids"] == first_payload["point_ids"]
    assert second_payload["upserted_count"] == 0
    assert second_payload["deduplicated_count"] == second_payload["input_chunk_count"]
    assert len(vector.upsert_calls) == 1


def test_rag_query_endpoint_returns_hits_and_propagates_correlation(client):
    vector = install_vector_fake(client)
    response = client.post(
        "/v1/rag/query",
        headers={"X-Correlation-ID": "rag-api-0002"},
        json={"query": "alpha", "limit": 3, "correlation_id": "rag-api-0002"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["collection"] == COLLECTION
    assert payload["hits"][0]["score"] == 0.9
    assert vector.search_requests[0].correlation_id == "rag-api-0002"


def test_rag_status_and_delete_endpoints(client):
    vector = install_vector_fake(client)
    ingest = client.post(
        "/v1/rag/ingest",
        headers={"X-Correlation-ID": "rag-api-0003"},
        json={"text": "Alpha beta gamma.", "correlation_id": "rag-api-0003"},
    )
    assert ingest.status_code == 200
    content_hash = ingest.json()["content_hash"]

    status = client.get("/v1/rag/status", headers={"X-Correlation-ID": "rag-api-0004"})
    assert status.status_code == 200
    assert status.json()["exists"] is True
    assert status.json()["points_count"] >= 1

    delete = client.post(
        "/v1/rag/delete",
        headers={"X-Correlation-ID": "rag-api-0005"},
        json={"content_hash": content_hash, "correlation_id": "rag-api-0005"},
    )
    assert delete.status_code == 200
    assert delete.json()["delete_status"] == "completed"
    assert vector.delete_selectors[-1] == {"content_hash": content_hash}


def test_rag_endpoint_rejects_mismatched_correlation(client):
    response = client.post(
        "/v1/rag/query",
        headers={"X-Correlation-ID": "rag-api-0006"},
        json={"query": "alpha", "correlation_id": "rag-api-0007"},
    )
    assert response.status_code == 400


def test_rag_ingest_requires_exactly_one_source(client):
    response = client.post(
        "/v1/rag/ingest",
        headers={"X-Correlation-ID": "rag-api-0008"},
        json={"correlation_id": "rag-api-0008"},
    )
    assert response.status_code == 422
    response = client.post(
        "/v1/rag/ingest",
        headers={"X-Correlation-ID": "rag-api-0008"},
        json={"text": "text", "source_url": "https://example.com", "correlation_id": "rag-api-0008"},
    )
    assert response.status_code == 422


def test_rag_delete_requires_a_selector(client):
    response = client.post(
        "/v1/rag/delete",
        headers={"X-Correlation-ID": "rag-api-0009"},
        json={"correlation_id": "rag-api-0009"},
    )
    assert response.status_code == 422


class FakeCursor:
    def __init__(self, row):
        self.row = row

    async def fetchone(self):
        return self.row


class FakeConnection:
    async def execute(self, query, params):
        thread_id = params[0]
        assert thread_id == "audit-thread-0001"
        if "count(*)" in query and "from checkpoints " in query:
            return FakeCursor({"count": 6})
        if "count(*)" in query and "from checkpoint_writes" in query:
            return FakeCursor({"count": 25})
        if "count(*)" in query and "from checkpoint_blobs" in query:
            return FakeCursor({"count": 10})
        if "order by checkpoint_id desc" in query:
            return FakeCursor({"checkpoint_id": "checkpoint-latest"})
        if "array_agg(distinct checkpoint_ns)" in query:
            return FakeCursor({"namespaces": [""]})
        if "array_agg(distinct channel)" in query:
            return FakeCursor({"channels": ["errors", "step_trace", "synthesis"]})
        raise AssertionError(query)


class FakePoolConnection:
    async def __aenter__(self):
        return FakeConnection()

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakePool:
    def connection(self):
        return FakePoolConnection()


def test_checkpoint_audit_returns_bounded_counts_without_raw_state(client):
    client.app.state.postgres_pool = FakePool()
    response = client.get("/v1/agent/checkpoints/audit-thread-0001", headers={"X-Correlation-ID": "audit-corr-0001"})
    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "contract_version": "v1",
        "status": "ok",
        "thread_id": "audit-thread-0001",
        "checkpoint_count": 6,
        "write_count": 25,
        "blob_count": 10,
        "checkpoint_namespaces": [""],
        "latest_checkpoint_id": "checkpoint-latest",
        "channels": ["errors", "step_trace", "synthesis"],
        "correlation_id": "audit-corr-0001",
    }


def test_checkpoint_audit_rejects_unsafe_thread_id(client):
    response = client.get("/v1/agent/checkpoints/bad%20id", headers={"X-Correlation-ID": "audit-corr-0002"})
    assert response.status_code == 422
