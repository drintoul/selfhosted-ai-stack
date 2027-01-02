"""Tests for the URL source registry: CRUD, scheduling eligibility, and refresh.

The registry is PostgreSQL-backed. These tests use an in-memory fake pool that
emulates the small SQL surface the module uses, so behavior is verified without
a live database: row semantics, uniqueness, due-source computation, and ingest
outcome recording are all registry logic, not SQL logic.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from harness.rag.sources import (
    SourceRefreshScheduler,
    SourceRegistryError,
    add_source,
    delete_source,
    due_sources,
    ingest_source,
    list_sources,
    update_source,
)

URL = "https://vendor.example.com/policy"


def _unwrap(value):
    return getattr(value, "obj", value)


class FakeCursor:
    def __init__(self, rows=None, rowcount=0):
        self._rows = list(rows or [])
        self.rowcount = rowcount

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return list(self._rows)


class FakeConnection:
    def __init__(self, store):
        self.store = store

    def _match(self, source_id):
        for row in self.store.values():
            if str(row["source_id"]) == str(source_id):
                return row
        return None

    async def execute(self, sql, params=None):
        normalized = " ".join(sql.split()).lower()
        if normalized.startswith("create table"):
            return FakeCursor()
        if normalized.startswith("insert into rag_sources"):
            source_id, url, collection, title, tags, interval = params
            if any(row["url"] == url for row in self.store.values()):
                raise Exception('duplicate key value violates unique constraint "rag_sources_url_key"')
            self.store[str(source_id)] = {
                "source_id": uuid.UUID(str(source_id)),
                "url": url,
                "collection": collection,
                "title": title,
                "tags": list(_unwrap(tags) or []),
                "refresh_interval_hours": interval,
                "created_at": datetime.now(UTC),
                "last_ingested_at": None,
                "last_ingest_status": None,
                "last_ingest_chunks": None,
                "last_error": None,
            }
            return FakeCursor(rowcount=1)
        if normalized.startswith("select") and "where source_id" in normalized:
            row = self._match(params[0])
            return FakeCursor(rows=[dict(row)] if row else [])
        if normalized.startswith("select") and "refresh_interval_hours is not null" in normalized:
            now = datetime.now(UTC)
            rows = []
            for row in self.store.values():
                interval = row["refresh_interval_hours"]
                if interval is None:
                    continue
                last = row["last_ingested_at"]
                if last is None or last + timedelta(hours=interval) < now:
                    rows.append({"source_id": row["source_id"], "url": row["url"], "collection": row["collection"]})
            rows.sort(key=lambda row: 0)
            return FakeCursor(rows=rows[:8])
        if normalized.startswith("select"):
            rows = sorted(self.store.values(), key=lambda row: row["created_at"], reverse=True)
            return FakeCursor(rows=[dict(row) for row in rows])
        if normalized.startswith("update rag_sources set collection"):
            collection, title, tags, interval, source_id = params
            row = self._match(source_id)
            if row:
                row["collection"] = collection
                row["title"] = title
                row["tags"] = list(_unwrap(tags) or [])
                row["refresh_interval_hours"] = interval
            return FakeCursor(rowcount=1 if row else 0)
        if normalized.startswith("update rag_sources set last_ingested_at"):
            status, chunks, error, source_id = params
            row = self._match(source_id)
            if row:
                row["last_ingested_at"] = datetime.now(UTC)
                row["last_ingest_status"] = status
                row["last_ingest_chunks"] = chunks
                row["last_error"] = error
            return FakeCursor(rowcount=1 if row else 0)
        if normalized.startswith("delete from rag_sources"):
            row = self._match(params[0])
            if row:
                del self.store[str(row["source_id"])]
                return FakeCursor(rowcount=1)
            return FakeCursor(rowcount=0)
        raise AssertionError(f"unexpected SQL in fake pool: {normalized[:80]}")


class _ConnectionContext:
    def __init__(self, store):
        self.store = store

    async def __aenter__(self):
        return FakeConnection(self.store)

    async def __aexit__(self, *exc):
        return False


class FakePool:
    def __init__(self):
        self.store = {}

    def connection(self):
        return _ConnectionContext(self.store)


def run(coroutine):
    return asyncio.run(coroutine)


def test_add_and_get_roundtrip():
    pool = FakePool()
    row = run(add_source(pool, url=URL, collection="policy-documents", title="Vendor policy", tags=["vendor"], refresh_interval_hours=168))
    assert row["url"] == URL
    assert row["collection"] == "policy-documents"
    assert row["title"] == "Vendor policy"
    assert row["tags"] == ["vendor"]
    assert row["refresh_interval_hours"] == 168
    assert row["last_ingested_at"] is None
    uuid.UUID(row["source_id"])


def test_add_duplicate_url_raises_conflict():
    pool = FakePool()
    run(add_source(pool, url=URL, collection="policy-documents"))
    with pytest.raises(SourceRegistryError) as excinfo:
        run(add_source(pool, url=URL, collection="other"))
    assert excinfo.value.status_code == 409


@pytest.mark.parametrize(
    "url,collection,interval",
    [
        ("ftp://example.com/x", "valid", None),
        ("https://example.com/" + "x" * 2100, "valid", None),
        (URL, "1starts-with-digit", None),
        (URL, "has spaces", None),
        (URL, "valid", 0),
        (URL, "valid", 8761),
    ],
)
def test_add_validation_rejects_bad_input(url, collection, interval):
    pool = FakePool()
    with pytest.raises(SourceRegistryError) as excinfo:
        run(add_source(pool, url=url, collection=collection, refresh_interval_hours=interval))
    assert excinfo.value.status_code == 422


def test_update_partial_fields_preserves_others():
    pool = FakePool()
    row = run(add_source(pool, url=URL, collection="policy-documents", title="original", refresh_interval_hours=168))
    updated = run(update_source(pool, row["source_id"], refresh_interval_hours=72))
    assert updated["refresh_interval_hours"] == 72
    assert updated["title"] == "original"
    assert updated["collection"] == "policy-documents"


def test_update_can_clear_schedule_with_null_interval():
    pool = FakePool()
    row = run(add_source(pool, url=URL, collection="policy-documents", refresh_interval_hours=168))
    cleared = run(update_source(pool, row["source_id"], refresh_interval_hours=None))
    assert cleared["refresh_interval_hours"] is None
    # omitted interval (sentinel) must leave a set schedule untouched
    untouched = run(update_source(pool, row["source_id"], title="renamed"))
    assert untouched["title"] == "renamed"
    assert untouched["refresh_interval_hours"] is None


def test_update_missing_source_returns_none():
    pool = FakePool()
    assert run(update_source(pool, str(uuid.uuid4()), title="x")) is None


def test_delete_returns_true_only_when_row_existed():
    pool = FakePool()
    row = run(add_source(pool, url=URL, collection="policy-documents"))
    assert run(delete_source(pool, row["source_id"])) is True
    assert run(delete_source(pool, row["source_id"])) is False
    assert run(list_sources(pool)) == []


def _set_last_ingested(pool, source_id, when):
    for row in pool.store.values():
        if str(row["source_id"]) == str(source_id):
            row["last_ingested_at"] = when
            row["last_ingest_status"] = "ok"


def test_due_sources_only_when_interval_elapsed():
    pool = FakePool()
    manual = run(add_source(pool, url="https://a.example.com/", collection="c_one"))
    fresh = run(add_source(pool, url="https://b.example.com/", collection="c_one", refresh_interval_hours=24))
    stale = run(add_source(pool, url="https://c.example.com/", collection="c_one", refresh_interval_hours=24))
    never = run(add_source(pool, url="https://d.example.com/", collection="c_one", refresh_interval_hours=24))
    _set_last_ingested(pool, fresh["source_id"], datetime.now(UTC))
    _set_last_ingested(pool, stale["source_id"], datetime.now(UTC) - timedelta(hours=25))

    due = run(due_sources(pool))
    due_ids = {str(row["source_id"]) for row in due}
    assert str(stale["source_id"]) in due_ids  # interval elapsed
    assert str(never["source_id"]) in due_ids  # never ingested but scheduled
    assert str(fresh["source_id"]) not in due_ids  # inside interval
    assert str(manual["source_id"]) not in due_ids  # manual-only


def test_ingest_source_success_records_ok_and_chunks():
    pool = FakePool()
    row = run(add_source(pool, url=URL, collection="policy-documents"))

    class Result:
        input_chunk_count = 7

    async def ingest_fn(payload, collection, source_url):
        assert str(payload.source_url) == URL
        assert collection == "policy-documents"
        assert source_url == URL
        return Result()

    updated = run(ingest_source(pool, row["source_id"], ingest_fn=ingest_fn))
    assert updated["last_ingest_status"] == "ok"
    assert updated["last_ingest_chunks"] == 7
    assert updated["last_error"] is None
    assert updated["last_ingested_at"] is not None


def test_ingest_source_failure_records_error_and_raises_502():
    pool = FakePool()
    row = run(add_source(pool, url=URL, collection="policy-documents"))

    async def failing_ingest(payload, collection, source_url):
        raise RuntimeError("scrape exploded")

    with pytest.raises(SourceRegistryError) as excinfo:
        run(ingest_source(pool, row["source_id"], ingest_fn=failing_ingest))
    assert excinfo.value.status_code == 502

    rows = run(list_sources(pool))
    assert rows[0]["last_ingest_status"] == "error"
    assert "scrape exploded" in rows[0]["last_error"]
    assert rows[0]["last_ingest_chunks"] is None


def test_ingest_source_missing_raises_404():
    pool = FakePool()

    async def ingest_fn(payload, collection, source_url):
        raise AssertionError("must not be called")

    with pytest.raises(SourceRegistryError) as excinfo:
        run(ingest_source(pool, str(uuid.uuid4()), ingest_fn=ingest_fn))
    assert excinfo.value.status_code == 404


def test_scheduler_refreshes_due_sources_and_stops_cleanly():
    async def scenario():
        pool = FakePool()
        row = await add_source(pool, url=URL, collection="policy-documents", refresh_interval_hours=24)
        calls = []

        class Result:
            input_chunk_count = 3

        async def ingest_fn(payload, collection, source_url):
            calls.append(str(payload.source_url))
            return Result()

        scheduler = SourceRefreshScheduler(pool, ingest_fn, interval_seconds=0.01)
        scheduler.start()
        await asyncio.sleep(0.08)
        await scheduler.aclose()
        assert URL in calls
        refreshed = await list_sources(pool)
        assert refreshed[0]["last_ingest_status"] == "ok"
        assert str(row["source_id"]) == refreshed[0]["source_id"]

    asyncio.run(scenario())


def test_scheduler_survives_ingest_failure_and_continues():
    async def scenario():
        pool = FakePool()
        await add_source(pool, url=URL, collection="policy-documents", refresh_interval_hours=24)

        async def failing(payload, collection, source_url):
            raise RuntimeError("vendor down")

        scheduler = SourceRefreshScheduler(pool, failing, interval_seconds=0.01)
        scheduler.start()
        await asyncio.sleep(0.05)
        await scheduler.aclose()
        rows = await list_sources(pool)
        # failure is recorded on the row; the loop itself did not crash
        assert rows[0]["last_ingest_status"] == "error"

    asyncio.run(scenario())
