import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import ValidationError

from harness.adapters.base import AdapterError
from harness.adapters.browser import BrowserAdapter
from harness.adapters.scraper import ScraperAdapter
from harness.adapters.vector import VectorAdapter
from harness.config import Settings
from harness.contracts.v1.browser import BrowserRenderRequest
from harness.contracts.v1.rag import (
    RagDeleteRequest,
    RagDeleteResponse,
    RagIngestRequest,
    RagIngestResponse,
    RagQueryRequest,
    RagQueryResponse,
    RagSearchHit,
    RagStatusResponse,
)
from harness.contracts.v1.scraper import ScrapeRequest
from harness.contracts.v1.vector import VectorDeleteRequest, VectorDocument, VectorSearchRequest, VectorUpsertRequest
from harness.policy.egress import EgressPolicyError, resolve_and_validate_egress_url
from harness.rag.chunking import ChunkingError, chunk_document_text, normalize_document_text, sha256_text

_RAG_POINT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://selfhosted-ai-stack.local/rag-points/v1")


class RagPipelineError(Exception):
    """A sanitized RAG pipeline failure suitable for an internal API error."""

    def __init__(self, message: str, *, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def deterministic_point_id(collection: str, source_identity: str, chunk_index: int) -> uuid.UUID:
    return uuid.uuid5(_RAG_POINT_NAMESPACE, f"{collection}\0{source_identity}\0{chunk_index}")


async def extract_url_text(
    *,
    url,
    settings: Settings,
    scraper_adapter: ScraperAdapter,
    browser_adapter: BrowserAdapter,
    correlation_id: str,
) -> tuple[str, Literal["scrape", "browser"]]:
    try:
        await resolve_and_validate_egress_url(str(url))
    except EgressPolicyError as exc:
        raise RagPipelineError("source URL violates egress policy", status_code=400) from exc

    scrape_failure = None
    try:
        scrape_response = await scraper_adapter.scrape(
            ScrapeRequest(
                url=url,
                formats=["markdown", "html"],
                timeout_ms=settings.rag_scrape_timeout_ms,
                correlation_id=correlation_id,
            )
        )
        scrape_content = (scrape_response.markdown or "").strip() or (scrape_response.html or "").strip()
        if scrape_response.requires_js:
            scrape_failure = "javascript rendering required"
        elif scrape_response.status_code >= 400:
            scrape_failure = "scrape returned an unsuccessful page status"
        elif not scrape_content:
            scrape_failure = "scrape returned empty content"
        else:
            return scrape_content, "scrape"
    except (AdapterError, ValidationError, ValueError):
        scrape_failure = "scrape unavailable"

    try:
        await resolve_and_validate_egress_url(str(url))
        browser_response = await browser_adapter.render(
            BrowserRenderRequest(
                url=url,
                timeout_ms=settings.rag_browser_timeout_ms,
                wait_after_load_ms=settings.rag_browser_wait_after_load_ms,
                correlation_id=correlation_id,
            )
        )
        browser_content = browser_response.text.strip()
        if browser_response.status_code >= 400:
            raise RagPipelineError("source extraction failed")
        if not browser_content:
            raise RagPipelineError("source extraction returned empty content")
        return browser_content, "browser"
    except RagPipelineError:
        raise
    except EgressPolicyError as exc:
        raise RagPipelineError("source URL violates egress policy", status_code=400) from exc
    except (AdapterError, ValidationError, ValueError) as exc:
        detail = scrape_failure or "scrape failed"
        raise RagPipelineError(f"source extraction failed after {detail} and browser fallback failure") from exc


def build_chunk_records(
    *,
    canonical_text: str,
    source_identity: str,
    collection: str,
    settings: Settings,
) -> tuple[list[str], list[str]]:
    chunks = chunk_document_text(
        canonical_text,
        chunk_chars=settings.rag_chunk_chars,
        overlap_chars=settings.rag_chunk_overlap_chars,
        max_chunks=settings.rag_max_chunks,
    )
    point_ids = [str(deterministic_point_id(collection, source_identity, index)) for index in range(len(chunks))]
    return chunks, point_ids


async def ingest_document(
    payload: RagIngestRequest,
    *,
    settings: Settings,
    scraper_adapter: ScraperAdapter,
    browser_adapter: BrowserAdapter,
    vector_adapter: VectorAdapter,
    correlation_id: str,
) -> RagIngestResponse:
    thread_id = payload.thread_id or str(uuid.uuid4())
    source_url = str(payload.source_url) if payload.source_url is not None else None
    if payload.text is not None:
        raw_text = payload.text
        source_type: Literal["text", "url"] = "text"
        source_adapter: Literal["none", "scrape", "browser"] = "none"
    else:
        raw_text, extracted_adapter = await extract_url_text(
            url=payload.source_url,
            settings=settings,
            scraper_adapter=scraper_adapter,
            browser_adapter=browser_adapter,
            correlation_id=correlation_id,
        )
        source_type = "url"
        source_adapter = extracted_adapter

    try:
        canonical_text = normalize_document_text(raw_text)
    except ChunkingError as exc:
        raise RagPipelineError(str(exc), status_code=422) from exc
    if len(canonical_text) > settings.rag_max_source_chars:
        raise RagPipelineError("document exceeds the configured maximum source size", status_code=422)

    content_hash = sha256_text(canonical_text)
    if source_url is not None:
        source_identity = f"url:{source_url}"
    else:
        # Anonymous text has no stable external locator. Its content hash is the
        # identity, while URL documents intentionally overwrite in place per URL.
        source_identity = f"text-content:{content_hash}"

    try:
        chunks, point_ids = build_chunk_records(
            canonical_text=canonical_text,
            source_identity=source_identity,
            collection=settings.qdrant_collection,
            settings=settings,
        )
    except ChunkingError as exc:
        raise RagPipelineError(str(exc), status_code=422) from exc

    try:
        existing_payloads = await vector_adapter.get_point_payloads(point_ids, correlation_id=correlation_id)
    except AdapterError as exc:
        raise RagPipelineError("rag vector existence check failed") from exc

    existing_expected = [point_id for point_id in point_ids if point_id in existing_payloads]
    unchanged = len(existing_expected) == len(point_ids) and all(
        existing_payloads[point_id].get("content_hash") == content_hash
        and existing_payloads[point_id].get("chunk_count") == len(chunks)
        for point_id in point_ids
    )

    ingested_at = utc_now_iso()
    overwritten_count = 0
    upserted_count = 0
    deduplicated_count = 0

    try:
        if unchanged:
            deduplicated_count = len(chunks)
        else:
            overwritten_count = len(existing_expected)
            documents = []
            for index, (chunk, point_id) in enumerate(zip(chunks, point_ids, strict=True)):
                provenance = {
                    **payload.metadata,
                    "source_url": source_url,
                    "source_type": source_type,
                    "source_adapter": source_adapter,
                    "content_hash": content_hash,
                    "thread_id": thread_id,
                    "correlation_id": correlation_id,
                    "ingested_at": ingested_at,
                    "chunk_index": index,
                    "chunk_count": len(chunks),
                }
                documents.append(VectorDocument(id=uuid.UUID(point_id), text=chunk, metadata=provenance))
            upsert_response = await vector_adapter.upsert_texts(
                VectorUpsertRequest(documents=documents, correlation_id=correlation_id)
            )
            upserted_count = upsert_response.upserted_count

        # URL sources use stable per-index point IDs. Remove deterministic tail
        # slots after a successful overwrite so a shorter replacement cannot
        # leave stale chunks behind. Missing IDs are deleted idempotently.
        tail_ids = [
            str(deterministic_point_id(settings.qdrant_collection, source_identity, index))
            for index in range(len(chunks), settings.rag_max_chunks)
        ]
        if tail_ids:
            await vector_adapter.delete_point_ids(tail_ids, correlation_id=correlation_id)
    except AdapterError as exc:
        raise RagPipelineError("rag vector write failed") from exc

    return RagIngestResponse(
        status="ok",
        collection=settings.qdrant_collection,
        correlation_id=correlation_id,
        thread_id=thread_id,
        source_type=source_type,
        source_url=payload.source_url,
        source_adapter=source_adapter,
        content_hash=content_hash,
        input_chunk_count=len(chunks),
        upserted_count=upserted_count,
        deduplicated_count=deduplicated_count,
        overwritten_count=overwritten_count,
        point_ids=point_ids,
        ingested_at=ingested_at,
    )


async def query_documents(
    payload: RagQueryRequest,
    *,
    vector_adapter: VectorAdapter,
    correlation_id: str,
) -> RagQueryResponse:
    try:
        response = await vector_adapter.search_text(
            VectorSearchRequest(
                query=payload.query,
                limit=payload.limit,
                score_threshold=payload.score_threshold,
                correlation_id=correlation_id,
            )
        )
    except AdapterError as exc:
        raise RagPipelineError("rag vector query failed") from exc
    return RagQueryResponse(
        status="ok",
        collection=response.collection,
        correlation_id=correlation_id,
        hits=[
            RagSearchHit(id=hit.id, score=hit.score, text=hit.text, metadata=hit.metadata)
            for hit in response.hits
        ],
    )


async def delete_documents(
    payload: RagDeleteRequest,
    *,
    vector_adapter: VectorAdapter,
    correlation_id: str,
) -> RagDeleteResponse:
    selector: dict[str, str] = {}
    if payload.content_hash is not None:
        selector["content_hash"] = payload.content_hash
    if payload.thread_id is not None:
        selector["thread_id"] = payload.thread_id
    if payload.source_url is not None:
        selector["source_url"] = str(payload.source_url)
    try:
        response = await vector_adapter.delete_by_metadata(
            VectorDeleteRequest(selector=selector, correlation_id=correlation_id)
        )
    except AdapterError as exc:
        raise RagPipelineError("rag vector delete failed") from exc
    return RagDeleteResponse(
        status="ok",
        collection=response.collection,
        correlation_id=correlation_id,
        delete_status=response.status,
    )


async def collection_status(
    *,
    vector_adapter: VectorAdapter,
    correlation_id: str,
) -> RagStatusResponse:
    try:
        response = await vector_adapter.collection_status(correlation_id=correlation_id)
    except AdapterError as exc:
        raise RagPipelineError("rag vector status failed") from exc
    return RagStatusResponse(
        status="ok",
        collection=response.collection,
        exists=response.exists,
        points_count=response.points_count,
        vector_size=response.vector_size,
        distance=response.distance,
        correlation_id=correlation_id,
    )
