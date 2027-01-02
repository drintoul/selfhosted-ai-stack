import asyncio
import uuid

from harness.adapters.vector import VectorAdapter
from harness.contracts.v1.rag import RagDeleteRequest, RagIngestRequest, RagQueryRequest
from harness.contracts.v1.scraper import ScrapeResponse
from harness.contracts.v1.vector import VectorCollectionStatus, VectorDeleteResponse, VectorSearchHit, VectorSearchResponse, VectorUpsertResponse
from harness.rag.pipeline import RagPipelineError, collection_status, delete_documents, ingest_document, query_documents
from test_api_smoke import make_settings
from test_smoke_graph import RecordingBrowserAdapter, RecordingScraperAdapter

CID = "rag-test-0001"
THREAD = "rag-test-thread"
COLLECTION = "harness_test"
URL = "https://example.com/page"


class FakeVectorAdapter(VectorAdapter):
    def __init__(self):
        self.points = {}
        self.upsert_calls = []
        self.deleted_id_batches = []
        self.delete_selectors = []
        self.search_requests = []

    async def upsert_texts(self, request):
        self.upsert_calls.append(request)
        ids = []
        for document in request.documents:
            point_id = str(document.id)
            ids.append(point_id)
            self.points[point_id] = {"text": document.text, **document.metadata}
        return VectorUpsertResponse(collection=COLLECTION, upserted_count=len(ids), ids=ids, correlation_id=request.correlation_id)

    async def search_text(self, request):
        self.search_requests.append(request)
        return VectorSearchResponse(
            collection=COLLECTION,
            hits=[
                VectorSearchHit(
                    id="point-1",
                    score=0.9,
                    text="matched chunk",
                    metadata={"content_hash": "a" * 64, "source_url": URL},
                )
            ],
            correlation_id=request.correlation_id,
        )

    async def collection_status(self, correlation_id=None, collection=None):
        return VectorCollectionStatus(
            collection=COLLECTION,
            exists=bool(self.points),
            points_count=len(self.points),
            vector_size=2 if self.points else None,
            distance="Cosine" if self.points else None,
            correlation_id=correlation_id,
        )

    async def get_point_payloads(self, ids, correlation_id=None, collection=None):
        return {point_id: self.points[point_id] for point_id in ids if point_id in self.points}

    async def delete_point_ids(self, ids, correlation_id=None, collection=None):
        self.deleted_id_batches.append(list(ids))
        for point_id in ids:
            self.points.pop(point_id, None)
        return VectorDeleteResponse(collection=COLLECTION, status="completed", correlation_id=correlation_id)

    async def delete_by_metadata(self, request):
        self.delete_selectors.append(dict(request.selector))
        for point_id, payload in list(self.points.items()):
            if all(payload.get(key) == value for key, value in request.selector.items()):
                del self.points[point_id]
        return VectorDeleteResponse(collection=COLLECTION, status="completed", correlation_id=request.correlation_id)


class MutableScraperAdapter(RecordingScraperAdapter):
    content = "Initial source content."

    async def scrape(self, request):
        self.requests.append(request)
        return ScrapeResponse(
            url=request.url,
            status_code=200,
            markdown=self.content,
            requires_js=False,
            correlation_id=request.correlation_id,
        )


def ingest_text(vector, text="Alpha beta gamma.", *, thread=THREAD):
    settings = make_settings()
    return asyncio.run(
        ingest_document(
            RagIngestRequest(text=text, thread_id=thread, correlation_id=CID),
            settings=settings,
            scraper_adapter=RecordingScraperAdapter(),
            browser_adapter=RecordingBrowserAdapter(),
            vector_adapter=vector,
            correlation_id=CID,
        )
    )


def test_text_ingest_writes_deterministic_chunks_with_required_provenance():
    vector = FakeVectorAdapter()
    response = ingest_text(vector)
    assert response.status == "ok"
    assert response.collection == COLLECTION
    assert response.source_type == "text"
    assert response.source_adapter == "none"
    assert len(response.content_hash) == 64
    assert response.input_chunk_count >= 1
    assert response.upserted_count == response.input_chunk_count
    assert response.deduplicated_count == 0
    assert set(response.point_ids) == set(vector.points)
    point = vector.points[response.point_ids[0]]
    assert point["content_hash"] == response.content_hash
    assert point["thread_id"] == THREAD
    assert point["correlation_id"] == CID
    assert point["source_type"] == "text"
    assert point["source_adapter"] == "none"
    assert point["chunk_index"] == 0
    assert point["chunk_count"] == response.input_chunk_count
    assert point["ingested_at"].endswith("Z")


def test_repeated_text_ingest_is_idempotent_and_deduplicated():
    vector = FakeVectorAdapter()
    first = ingest_text(vector)
    second = ingest_text(vector)
    assert second.point_ids == first.point_ids
    assert second.upserted_count == 0
    assert second.deduplicated_count == second.input_chunk_count
    assert len(vector.upsert_calls) == 1


def test_url_ingest_overwrites_same_point_ids_and_removes_stale_tail_chunks():
    settings = make_settings().model_copy(update={"rag_chunk_chars": 200, "rag_chunk_overlap_chars": 20})
    vector = FakeVectorAdapter()
    scraper = MutableScraperAdapter()
    browser = RecordingBrowserAdapter()

    async def ingest_current():
        return await ingest_document(
            RagIngestRequest(source_url=URL, thread_id=THREAD, correlation_id=CID),
            settings=settings,
            scraper_adapter=scraper,
            browser_adapter=browser,
            vector_adapter=vector,
            correlation_id=CID,
        )

    scraper.content = "x" * 500
    first = asyncio.run(ingest_current())
    assert first.input_chunk_count > 1
    first_ids = list(first.point_ids)

    scraper.content = "short replacement"
    second = asyncio.run(ingest_current())
    assert second.point_ids[0] == first_ids[0]
    assert second.input_chunk_count == 1
    assert second.overwritten_count == 1
    assert second.upserted_count == 1
    assert list(vector.points) == [second.point_ids[0]]
    assert vector.points[second.point_ids[0]]["text"] == "short replacement"
    assert vector.points[second.point_ids[0]]["source_adapter"] == "scrape"


def test_unchanged_url_ingest_is_deduplicated_without_rewrite():
    vector = FakeVectorAdapter()
    scraper = MutableScraperAdapter()
    browser = RecordingBrowserAdapter()
    settings = make_settings()

    async def ingest_current():
        return await ingest_document(
            RagIngestRequest(source_url=URL, thread_id=THREAD, correlation_id=CID),
            settings=settings,
            scraper_adapter=scraper,
            browser_adapter=browser,
            vector_adapter=vector,
            correlation_id=CID,
        )

    first = asyncio.run(ingest_current())
    second = asyncio.run(ingest_current())
    assert second.point_ids == first.point_ids
    assert second.upserted_count == 0
    assert second.deduplicated_count == second.input_chunk_count
    assert len(vector.upsert_calls) == 1


def test_scrape_failure_uses_browser_fallback_content():
    vector = FakeVectorAdapter()
    settings = make_settings()
    response = asyncio.run(
        ingest_document(
            RagIngestRequest(source_url=URL, thread_id=THREAD, correlation_id=CID),
            settings=settings,
            scraper_adapter=RecordingScraperAdapter(mode="empty"),
            browser_adapter=RecordingBrowserAdapter(),
            vector_adapter=vector,
            correlation_id=CID,
        )
    )
    assert response.source_adapter == "browser"
    assert "Rendered source content." in vector.points[response.point_ids[0]]["text"]


def test_query_delete_and_status_delegate_with_correlation():
    vector = FakeVectorAdapter()
    query = asyncio.run(
        query_documents(
            RagQueryRequest(query="alpha", limit=3, correlation_id=CID),
            vector_adapter=vector,
            correlation_id=CID,
        )
    )
    assert query.hits[0].score == 0.9
    assert vector.search_requests[0].correlation_id == CID

    deleted = asyncio.run(
        delete_documents(
            RagDeleteRequest(content_hash="a" * 64, correlation_id=CID),
            vector_adapter=vector,
            correlation_id=CID,
        )
    )
    assert deleted.delete_status == "completed"
    assert vector.delete_selectors[-1] == {"content_hash": "a" * 64}

    status = asyncio.run(collection_status(vector_adapter=vector, correlation_id=CID))
    assert status.collection == COLLECTION
    assert status.correlation_id == CID

class OrderTrackingVectorAdapter(FakeVectorAdapter):
    def __init__(self):
        super().__init__()
        self.call_order = []

    async def delete_by_metadata(self, request):
        self.call_order.append(("delete", dict(request.selector), request.collection))
        return await super().delete_by_metadata(request)

    async def upsert_texts(self, request):
        self.call_order.append(("upsert", len(request.documents), request.collection))
        return await super().upsert_texts(request)


class FailingDeleteVectorAdapter(FakeVectorAdapter):
    async def delete_by_metadata(self, request):
        from harness.adapters.base import AdapterError

        raise AdapterError("qdrant unreachable")


def ingest_url_with_replace(vector, *, replace, settings=None, url=URL):
    settings = settings or make_settings()
    scraper = MutableScraperAdapter()
    scraper.content = "Fresh replacement content for the source document."
    return asyncio.run(
        ingest_document(
            RagIngestRequest(source_url=url, thread_id=THREAD, correlation_id=CID),
            settings=settings,
            scraper_adapter=scraper,
            browser_adapter=RecordingBrowserAdapter(),
            vector_adapter=vector,
            correlation_id=CID,
            replace_existing_source=replace,
        )
    )


def test_replace_existing_source_deletes_stale_chunks_before_upsert():
    vector = OrderTrackingVectorAdapter()
    response = ingest_url_with_replace(vector, replace=True)

    delete_calls = [entry for entry in vector.call_order if entry[0] == "delete"]
    upsert_calls = [entry for entry in vector.call_order if entry[0] == "upsert"]
    assert delete_calls == [("delete", {"source_url": URL}, COLLECTION)]
    assert upsert_calls, "upsert must follow the delete"
    # delete strictly precedes upsert so superseded chunks never coexist with replacements
    first_delete = vector.call_order.index(delete_calls[0])
    first_upsert = vector.call_order.index(upsert_calls[0])
    assert first_delete < first_upsert
    assert response.status == "ok"


def test_replace_existing_source_removes_prior_version_chunks():
    vector = FakeVectorAdapter()
    first = ingest_url_with_replace(vector, replace=True)
    assert vector.points, "first ingest must write chunks"

    # simulate a second-generation document: points keyed to the same url exist
    # under stale content that the refresh must eliminate before re-upserting
    stale_marker = str(uuid.uuid4())
    vector.points[stale_marker] = {"text": "superseded policy text", "source_url": URL, "content_hash": "b" * 64}

    ingest_url_with_replace(vector, replace=True)
    assert stale_marker not in vector.points
    assert all(payload.get("source_url") == URL for payload in vector.points.values())
    assert first.point_ids[0] in vector.points


def test_replace_delete_failure_aborts_before_any_mutation():
    vector = FailingDeleteVectorAdapter()
    import pytest as _pytest

    with _pytest.raises(RagPipelineError, match="stale chunk cleanup"):
        ingest_url_with_replace(vector, replace=True)
    assert vector.upsert_calls == []
    assert vector.points == {}


def test_default_ingest_does_not_delete_by_metadata():
    vector = OrderTrackingVectorAdapter()
    ingest_url_with_replace(vector, replace=False)
    assert [entry for entry in vector.call_order if entry[0] == "delete"] == []


def test_replace_existing_source_ignored_for_text_ingest():
    vector = OrderTrackingVectorAdapter()
    settings = make_settings()
    asyncio.run(
        ingest_document(
            RagIngestRequest(text="plain text document", thread_id=THREAD, correlation_id=CID),
            settings=settings,
            scraper_adapter=RecordingScraperAdapter(),
            browser_adapter=RecordingBrowserAdapter(),
            vector_adapter=vector,
            correlation_id=CID,
            replace_existing_source=True,
        )
    )
    # no source_url means nothing can be selectively replaced; delete must not fire
    assert [entry for entry in vector.call_order if entry[0] == "delete"] == []

