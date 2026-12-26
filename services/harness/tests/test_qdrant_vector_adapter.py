import asyncio
import json
import math
import uuid

import httpx
import pytest

from harness.adapters.inference import InferenceAdapter
from harness.adapters.qdrant import QdrantVectorAdapter, QdrantVectorError
from harness.contracts.v1.inference import EmbeddingResponse, InferenceResponse
from harness.contracts.v1.vector import VectorDocument, VectorSearchRequest, VectorUpsertRequest

CID = "vector-test-0001"
COLLECTION = "harness_test"


class FakeInferenceAdapter(InferenceAdapter):
    def __init__(self, dimensions=2):
        self.dimensions = dimensions
        self.requests = []

    async def generate(self, request):
        return InferenceResponse(role=request.role, model="unused", content="unused", prompt_tokens=0, completion_tokens=0)

    async def embed(self, request):
        self.requests.append(request)
        return EmbeddingResponse(
            model="configured-test-embedding-model",
            embeddings=[[0.1 + index, 0.2 + index][: self.dimensions] for index, _ in enumerate(request.inputs)],
            correlation_id=request.correlation_id,
        )


def make_adapter(handler, inference=None, *, max_retries=0):
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://qdrant.test")
    adapter = QdrantVectorAdapter(
        base_url="http://qdrant.test",
        api_key="test-qdrant-key",
        collection=COLLECTION,
        distance="Cosine",
        inference_adapter=inference or FakeInferenceAdapter(),
        timeout=httpx.Timeout(1.0),
        max_retries=max_retries,
        retry_backoff_ms=0,
        correlation_id_header="X-Correlation-ID",
        client=client,
    )
    return adapter


def collection_config(size=2, distance="Cosine"):
    return {"status": "ok", "result": {"config": {"params": {"vectors": {"size": size, "distance": distance}}}}}


def completed():
    return {"status": "ok", "result": {"status": "completed", "operation_id": 1}}


def upsert_request():
    return VectorUpsertRequest(
        documents=[VectorDocument(text="first document", metadata={"source": "unit-test"})],
        correlation_id=CID,
    )


def test_upsert_embeds_infers_dimensions_creates_collection_and_propagates_correlation():
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "GET" and request.url.path == f"/collections/{COLLECTION}":
            return httpx.Response(404, json={"status": "error"})
        if request.method == "PUT" and request.url.path == f"/collections/{COLLECTION}":
            return httpx.Response(200, json={"status": "ok", "result": True})
        if request.method == "PUT" and request.url.path == f"/collections/{COLLECTION}/points":
            return httpx.Response(200, json=completed())
        return httpx.Response(500, json={"error": "unexpected request"})

    inference = FakeInferenceAdapter()
    adapter = make_adapter(handler, inference)
    response = asyncio.run(adapter.upsert_texts(upsert_request()))

    assert response.collection == COLLECTION
    assert response.upserted_count == 1
    uuid.UUID(response.ids[0])
    assert len(inference.requests) == 1
    assert inference.requests[0].correlation_id == CID
    assert inference.requests[0].role.value == "embeddings"
    assert [request.method for request in seen] == ["GET", "PUT", "PUT"]
    create_payload = json.loads(seen[1].content)
    assert create_payload == {"vectors": {"size": 2, "distance": "Cosine"}}
    points_payload = json.loads(seen[2].content)
    point = points_payload["points"][0]
    assert point["id"] == response.ids[0]
    assert point["vector"] == [0.1, 0.2]
    assert point["payload"] == {"text": "first document", "metadata": {"source": "unit-test"}}
    assert seen[2].url.params["wait"] == "true"
    for outbound in seen:
        assert outbound.headers["api-key"] == "test-qdrant-key"
        assert outbound.headers["X-Correlation-ID"] == CID


def test_upsert_uses_existing_matching_collection_without_recreate():
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=collection_config())
        return httpx.Response(200, json=completed())

    adapter = make_adapter(handler)
    asyncio.run(adapter.upsert_texts(upsert_request()))
    assert [request.method for request in seen] == ["GET", "PUT"]
    assert seen[1].url.path.endswith("/points")


@pytest.mark.parametrize(("size", "distance"), [(3, "Cosine"), (2, "Dot")])
def test_existing_collection_dimension_or_distance_mismatch_is_rejected(size, distance):
    def handler(request):
        return httpx.Response(200, json=collection_config(size=size, distance=distance))

    adapter = make_adapter(handler)
    with pytest.raises(QdrantVectorError, match="configuration does not match"):
        asyncio.run(adapter.upsert_texts(upsert_request()))


def test_embedding_count_mismatch_is_rejected_before_qdrant_write():
    class BadInference(FakeInferenceAdapter):
        async def embed(self, request):
            return EmbeddingResponse(model="configured-test-embedding-model", embeddings=[[0.1, 0.2]])

    def handler(request):
        raise AssertionError("qdrant should not be called")

    adapter = make_adapter(handler, BadInference())
    request = VectorUpsertRequest(documents=[VectorDocument(text="one"), VectorDocument(text="two")], correlation_id=CID)
    with pytest.raises(QdrantVectorError, match="count does not match"):
        asyncio.run(adapter.upsert_texts(request))


def test_non_finite_embedding_value_is_rejected_before_qdrant_write():
    class BadInference(FakeInferenceAdapter):
        async def embed(self, request):
            return EmbeddingResponse(model="configured-test-embedding-model", embeddings=[[math.nan, 0.2]])

    def handler(request):
        raise AssertionError("qdrant should not be called")

    adapter = make_adapter(handler, BadInference())
    with pytest.raises(QdrantVectorError, match="finite"):
        asyncio.run(adapter.upsert_texts(upsert_request()))


def test_nonserializable_metadata_is_rejected_before_qdrant_write():
    def handler(request):
        raise AssertionError("qdrant should not be called")

    adapter = make_adapter(handler)
    request = VectorUpsertRequest(documents=[VectorDocument(text="text", metadata={"bad": object()})], correlation_id=CID)
    with pytest.raises(QdrantVectorError, match="JSON serializable"):
        asyncio.run(adapter.upsert_texts(request))


def test_search_embeds_query_and_normalizes_hits():
    seen = []
    hit_id = str(uuid.uuid4())

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "result": [
                    {
                        "id": hit_id,
                        "score": 0.91,
                        "payload": {"text": "matched text", "metadata": {"source": "unit-test"}},
                    }
                ],
            },
        )

    inference = FakeInferenceAdapter()
    adapter = make_adapter(handler, inference)
    response = asyncio.run(adapter.search_text(VectorSearchRequest(query="search query", limit=3, correlation_id=CID)))

    assert response.collection == COLLECTION
    assert response.correlation_id == CID
    assert len(response.hits) == 1
    assert response.hits[0].id == hit_id
    assert response.hits[0].score == 0.91
    assert response.hits[0].text == "matched text"
    assert response.hits[0].metadata == {"source": "unit-test"}
    assert inference.requests[0].inputs == ["search query"]
    assert inference.requests[0].correlation_id == CID
    assert seen[0].url.path == f"/collections/{COLLECTION}/points/search"
    payload = json.loads(seen[0].content)
    assert payload["limit"] == 3
    assert payload["with_payload"] is True
    assert payload["with_vector"] is False
    assert seen[0].headers["X-Correlation-ID"] == CID


def test_search_malformed_result_raises_typed_error():
    def handler(request):
        return httpx.Response(200, json={"status": "ok", "result": {"not": "a list"}})

    adapter = make_adapter(handler)
    with pytest.raises(QdrantVectorError, match="result list"):
        asyncio.run(adapter.search_text(VectorSearchRequest(query="query", limit=1, correlation_id=CID)))


def test_authentication_error_is_not_retried():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": "unauthorized"})

    adapter = make_adapter(handler, max_retries=3)
    with pytest.raises(QdrantVectorError, match="HTTP 401"):
        asyncio.run(adapter.search_text(VectorSearchRequest(query="query", limit=1, correlation_id=CID)))
    assert calls == 1


def test_retryable_qdrant_error_is_retried_within_bound():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, json={"error": "temporary"})
        return httpx.Response(200, json={"status": "ok", "result": []})

    adapter = make_adapter(handler, max_retries=1)
    response = asyncio.run(adapter.search_text(VectorSearchRequest(query="query", limit=1, correlation_id=CID)))
    assert response.hits == []
    assert calls == 2
