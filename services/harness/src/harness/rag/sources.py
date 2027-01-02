"""URL source registry: canonical list of documents feeding the RAG vector store.

Records live in the shared harness PostgreSQL as JSON-friendly rows. Each source
can be ingested on demand or refreshed on a schedule by the in-process scheduler.
Re-ingestion is delete-then-ingest: stale chunks from the previous version are
removed only after the new extraction succeeds, so a vendor outage never blanks
existing knowledge base content.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Jsonb

from harness.contracts.v1.rag import RagIngestRequest

logger = logging.getLogger(__name__)

SOURCES_SCHEMA_STATEMENTS = (
    """
    create table if not exists rag_sources (
        source_id uuid primary key,
        url text not null unique,
        collection text not null,
        title text not null default '',
        tags jsonb not null default '[]'::jsonb,
        refresh_interval_hours integer null,
        created_at timestamptz not null default now(),
        last_ingested_at timestamptz null,
        last_ingest_status text null,
        last_ingest_chunks integer null,
        last_error text null
    )
    """,
)

_MAX_URL_LEN = 2048
_SAFE_COLLECTION = __import__("re").compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")


class SourceRegistryError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _validate(url: str, collection: str, refresh_interval_hours) -> None:
    if not url.startswith(("http://", "https://")) or len(url) > _MAX_URL_LEN:
        raise SourceRegistryError("url must be a bounded http(s) URL", 422)
    if not _SAFE_COLLECTION.fullmatch(collection or ""):
        raise SourceRegistryError("collection must be a safe collection name", 422)
    if refresh_interval_hours is not None and not 1 <= int(refresh_interval_hours) <= 8760:
        raise SourceRegistryError("refresh interval must be between 1 and 8760 hours", 422)


async def ensure_sources_schema(pool) -> None:
    async with pool.connection() as connection:
        for statement in SOURCES_SCHEMA_STATEMENTS:
            await connection.execute(statement)


def _row_to_dict(row) -> dict:
    result = dict(row)
    for key in ("created_at", "last_ingested_at"):
        if result.get(key) is not None:
            result[key] = result[key].isoformat()
    result["source_id"] = str(result["source_id"])
    return result


async def add_source(pool, *, url: str, collection: str, title: str = "", tags: list | None = None, refresh_interval_hours: int | None = None) -> dict:
    _validate(url, collection, refresh_interval_hours)
    source_id = str(uuid.uuid4())
    async with pool.connection() as connection:
        try:
            await connection.execute(
                "insert into rag_sources (source_id, url, collection, title, tags, refresh_interval_hours) values (%s, %s, %s, %s, %s, %s)",
                (source_id, url, collection, (title or "")[:256], Jsonb(tags or []), refresh_interval_hours),
            )
        except Exception as exc:
            if "unique" in str(exc).lower():
                raise SourceRegistryError("url is already registered", 409) from exc
            raise
    return await get_source(pool, source_id)


async def get_source(pool, source_id: str) -> dict | None:
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "select source_id, url, collection, title, tags, refresh_interval_hours, created_at, last_ingested_at, last_ingest_status, last_ingest_chunks, last_error from rag_sources where source_id = %s",
            (source_id,),
        )
        row = await cursor.fetchone()
    return _row_to_dict(row) if row else None


async def list_sources(pool) -> list[dict]:
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "select source_id, url, collection, title, tags, refresh_interval_hours, created_at, last_ingested_at, last_ingest_status, last_ingest_chunks, last_error from rag_sources order by created_at desc limit 512"
        )
        rows = await cursor.fetchall()
    return [_row_to_dict(row) for row in rows]


async def update_source(pool, source_id: str, *, collection: str | None = None, title: str | None = None, tags: list | None = None, refresh_interval_hours: int | None | type(...) = ...) -> dict | None:
    existing = await get_source(pool, source_id)
    if existing is None:
        return None
    new_collection = collection if collection is not None else existing["collection"]
    new_interval = existing["refresh_interval_hours"] if refresh_interval_hours is ... else refresh_interval_hours
    _validate(existing["url"], new_collection, new_interval)
    async with pool.connection() as connection:
        await connection.execute(
            "update rag_sources set collection = %s, title = %s, tags = %s, refresh_interval_hours = %s where source_id = %s",
            (new_collection, (title if title is not None else existing["title"])[:256], Jsonb(tags if tags is not None else existing["tags"]), new_interval, source_id),
        )
    return await get_source(pool, source_id)


async def delete_source(pool, source_id: str) -> bool:
    async with pool.connection() as connection:
        cursor = await connection.execute("delete from rag_sources where source_id = %s", (source_id,))
        return cursor.rowcount > 0


async def record_ingest_result(pool, source_id: str, *, status: str, chunks: int | None, error: str | None) -> None:
    async with pool.connection() as connection:
        await connection.execute(
            "update rag_sources set last_ingested_at = now(), last_ingest_status = %s, last_ingest_chunks = %s, last_error = %s where source_id = %s",
            (status, chunks, (error or "")[:512] or None, source_id),
        )


async def ingest_source(pool, source_id: str, *, ingest_fn) -> dict:
    """Re-ingest one source: extract first, delete stale chunks only on success, then ingest.

    ``ingest_fn`` is an async callable taking (ingest_payload, delete_collection, delete_source_url)
    that performs extraction + delete + upsert and returns the ingest response.
    """
    source = await get_source(pool, source_id)
    if source is None:
        raise SourceRegistryError("source not found", 404)
    try:
        result = await ingest_fn(
            RagIngestRequest(source_url=source["url"], collection=source["collection"]),
            source["collection"],
            source["url"],
        )
    except Exception as exc:
        await record_ingest_result(pool, source_id, status="error", chunks=None, error=str(exc)[:512])
        raise SourceRegistryError("source ingestion failed", 502) from exc
    chunks = getattr(result, "input_chunk_count", None)
    await record_ingest_result(pool, source_id, status="ok", chunks=chunks, error=None)
    return await get_source(pool, source_id)


async def due_sources(pool) -> list[dict]:
    async with pool.connection() as connection:
        cursor = await connection.execute(
            "select source_id, url, collection from rag_sources where refresh_interval_hours is not null and (last_ingested_at is null or last_ingested_at + (refresh_interval_hours || ' hours')::interval < now()) order by last_ingested_at asc nulls first limit 8"
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


class SourceRefreshScheduler:
    """In-process periodic refresh loop. Only refreshes when the harness is up;
    missed windows execute at the first wakeup after a restart."""

    def __init__(self, pool, ingest_fn, interval_seconds: int = 900):
        self.pool = pool
        self.ingest_fn = ingest_fn
        self.interval_seconds = interval_seconds
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                for row in await due_sources(self.pool):
                    try:
                        await ingest_source(self.pool, str(row["source_id"]), ingest_fn=self.ingest_fn)
                        logger.info("refreshed source", extra={"structured_fields": {"source_id": str(row["source_id"]), "url": row["url"][:120]}})
                    except Exception:
                        logger.warning("scheduled source refresh failed", extra={"structured_fields": {"source_id": str(row["source_id"])}})
            except Exception:
                logger.warning("source refresh scan failed")
            await asyncio.sleep(self.interval_seconds)

    async def aclose(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
