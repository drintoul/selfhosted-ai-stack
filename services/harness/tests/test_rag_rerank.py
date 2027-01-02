"""Tests for cross-encoder reranking: ordering, score attachment, fail-open behavior.

The ONNX cross-encoder itself is never loaded in tests — scoring is monkeypatched.
What is verified is the integration contract: overfetching, reordering, trimming,
rerank_score attachment, and the fail-open fallback that must keep retrieval
working when the reranker is unavailable.
"""

import asyncio
import json

import httpx

import harness.rag.rerank as rerank_module
from harness.contracts.v1.vector import VectorSearchHit, VectorSearchRequest
from harness.rag.rerank import rerank_hits
from test_qdrant_vector_adapter import CID, COLLECTION, FakeInferenceAdapter, make_adapter

MODEL = "test-rerank-model"


def make_hit(point_id, score, text, **metadata):
    return VectorSearchHit(id=point_id, score=score, text=text, metadata=metadata)


def test_rerank_reorders_by_cross_encoder_score_and_attaches_metadata(monkeypatch):
    hits = [
        make_hit("a", 0.9, "vector favorite but irrelevant"),
        make_hit("b", 0.8, "vector runner-up but semantically best"),
        make_hit("c", 0.7, "worst on both measures"),
    ]
    scores = {"vector favorite but irrelevant": -5.0, "vector runner-up but semantically best": 4.0, "worst on both measures": -9.0}
    monkeypatch.setattr(rerank_module, "_score_pairs", lambda model, query, texts: [scores[text] for text in texts])

    reranked = asyncio.run(rerank_hits("query", hits, model_name=MODEL, correlation_id=CID))

    assert [hit.id for hit in reranked] == ["b", "a", "c"]
    assert reranked[0].metadata["rerank_score"] == 4.0
    assert reranked[1].metadata["rerank_score"] == -5.0
    # original vector scores are preserved, not overwritten
    assert reranked[0].score == 0.8
    # inputs are frozen contracts and must not be mutated
    assert "rerank_score" not in hits[0].metadata


def test_rerank_returns_none_when_scorer_fails(monkeypatch):
    def explode(model, query, texts):
        raise RuntimeError("onnx runtime exploded")

    monkeypatch.setattr(rerank_module, "_score_pairs", explode)
    hits = [make_hit("a", 0.9, "one"), make_hit("b", 0.8, "two")]
    assert asyncio.run(rerank_hits("query", hits, model_name=MODEL)) is None


def test_rerank_passes_through_single_hit_without_scoring(monkeypatch):
    def forbidden(model, query, texts):
        raise AssertionError("scoring must not run for fewer than two hits")

    monkeypatch.setattr(rerank_module, "_score_pairs", forbidden)
    hits = [make_hit("a", 0.9, "only hit")]
    assert asyncio.run(rerank_hits("query", hits, model_name=MODEL)) is hits


def search_handler_hits(count):
    return [
        {
            "id": f"hit-{index}",
            "score": round(0.9 - index * 0.01, 4),
            "payload": {"text": f"document {index}", "idx": index},
        }
        for index in range(count)
    ]


def make_search_adapter(captured, hit_count=6, *, rerank_enabled=True, multiplier=4):
    def handler(request):
        captured.append(request)
        return httpx.Response(200, json={"status": "ok", "result": search_handler_hits(hit_count)})

    adapter = make_adapter(handler, FakeInferenceAdapter())
    adapter.rerank_enabled = rerank_enabled
    adapter.rerank_model = MODEL
    adapter.rerank_candidate_multiplier = multiplier
    return adapter


def test_adapter_overfetches_and_trims_to_requested_limit(monkeypatch):
    monkeypatch.setattr(rerank_module, "_score_pairs", lambda model, query, texts: list(range(len(texts))))
    captured = []
    adapter = make_search_adapter(captured, hit_count=6, multiplier=4)

    response = asyncio.run(adapter.search_text(VectorSearchRequest(query="q", limit=2, correlation_id=CID)))

    payload = json.loads(captured[0].content)
    assert payload["limit"] == 8  # limit x multiplier overfetch
    assert len(response.hits) == 2  # trimmed back to the requested limit


def test_adapter_reorders_hits_by_rerank_score(monkeypatch):
    # reverse the vector ordering: later hits score higher
    monkeypatch.setattr(rerank_module, "_score_pairs", lambda model, query, texts: [float(index) for index, _ in enumerate(texts)])
    captured = []
    adapter = make_search_adapter(captured, hit_count=4, multiplier=2)

    response = asyncio.run(adapter.search_text(VectorSearchRequest(query="q", limit=2, correlation_id=CID)))

    # best rerank score belongs to the last-fetched hit despite worst vector score
    assert response.hits[0].id == "hit-3"
    assert response.hits[0].metadata["rerank_score"] == 3.0
    assert response.hits[1].id == "hit-2"


def test_adapter_falls_back_to_vector_ordering_when_reranker_fails(monkeypatch):
    def explode(model, query, texts):
        raise RuntimeError("model cache missing")

    monkeypatch.setattr(rerank_module, "_score_pairs", explode)
    captured = []
    adapter = make_search_adapter(captured, hit_count=4, multiplier=2)

    response = asyncio.run(adapter.search_text(VectorSearchRequest(query="q", limit=2, correlation_id=CID)))

    # original vector ordering, no rerank metadata, no error
    assert [hit.id for hit in response.hits] == ["hit-0", "hit-1", "hit-2", "hit-3"][: len(response.hits)]
    assert response.hits[0].id == "hit-0"
    assert "rerank_score" not in response.hits[0].metadata


def test_adapter_without_rerank_does_not_overfetch(monkeypatch):
    def forbidden(model, query, texts):
        raise AssertionError("reranker must not run when disabled")

    monkeypatch.setattr(rerank_module, "_score_pairs", forbidden)
    captured = []
    adapter = make_search_adapter(captured, hit_count=3, rerank_enabled=False)

    response = asyncio.run(adapter.search_text(VectorSearchRequest(query="q", limit=2, correlation_id=CID)))

    payload = json.loads(captured[0].content)
    assert payload["limit"] == 2
    assert all("rerank_score" not in hit.metadata for hit in response.hits)
