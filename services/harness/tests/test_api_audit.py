from test_api_rag import install_vector_fake
from test_api_smoke import client  # noqa: F401 - pytest fixture reuse


class FakeAuditConnection:
    def __init__(self, pool):
        self.pool = pool

    async def execute(self, query, params=()):
        compact = " ".join(query.split())
        self.pool.calls.append((compact, params))
        return FakeCursor(self.pool.rows if compact.startswith("select id::text, event_type") else [])

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    async def fetchall(self):
        return self.rows


class FakeAuditPool:
    def __init__(self):
        self.calls = []
        self.rows = []

    def connection(self):
        return FakeAuditConnection(self)


def make_row(**overrides):
    row = {
        "id": "0194c1c7-audit-row-0001",
        "event_type": "rag_query",
        "correlation_id": "audit-row-correlation-0001",
        "thread_id": None,
        "status": "ok",
        "metadata": {"hit_count": 2},
        "created_at": "2026-12-28T00:00:00+00:00",
    }
    row.update(overrides)
    return row


def test_audit_events_endpoint_queries_bounded_events_and_redacts_rows(client):
    pool = FakeAuditPool()
    pool.rows = [
        make_row(),
        make_row(
            id="0194c1c7-audit-row-0002",
            event_type="agent_smoke",
            correlation_id="audit-row-correlation-0002",
            thread_id="audit-thread-0001",
            status="error",
            metadata={"error_count": 1, "query": "raw query text must not be exposed"},
        ),
    ]
    client.app.state.postgres_pool = pool

    response = client.get(
        "/v1/audit/events?limit=5&event_type=rag_query&thread_id=audit-thread-0001&correlation_id=audit-filter-0001",
        headers={"X-Correlation-ID": "audit-api-0001"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["correlation_id"] == "audit-api-0001"
    assert payload["events"][0]["metadata"] == {"hit_count": 2}
    assert payload["events"][1]["metadata"] == {"error_count": 1}
    assert "raw query text" not in response.text

    select_calls = [call for call in pool.calls if call[0].startswith("select id::text, event_type")]
    assert len(select_calls) == 1
    assert "limit %s" in select_calls[0][0]
    assert select_calls[0][1] == ("rag_query", "audit-thread-0001", "audit-filter-0001", 5)


def test_rag_query_writes_bounded_audit_metadata(client):
    install_vector_fake(client)
    pool = FakeAuditPool()
    client.app.state.postgres_pool = pool

    response = client.post(
        "/v1/rag/query",
        headers={"X-Correlation-ID": "audit-write-0001"},
        json={"query": "sensitive raw query body", "correlation_id": "audit-write-0001"},
    )

    assert response.status_code == 200
    inserts = [call for call in pool.calls if call[0].startswith("insert into audit_events")]
    assert len(inserts) == 1
    params = inserts[0][1]
    assert params[1] == "rag_query"
    assert params[2] == "audit-write-0001"
    metadata = params[5].obj
    assert metadata["hit_count"] == 1
    assert params[4] == "ok"
    assert "query" not in metadata
    assert "sensitive raw query body" not in str(metadata)



def test_blocked_rag_url_writes_error_audit_without_source_url(client):
    pool = FakeAuditPool()
    client.app.state.postgres_pool = pool

    response = client.post(
        "/v1/rag/ingest",
        headers={"X-Correlation-ID": "audit-blocked-0001"},
        json={"source_url": "http://127.0.0.1/", "correlation_id": "audit-blocked-0001"},
    )

    assert response.status_code == 400
    inserts = [call for call in pool.calls if call[0].startswith("insert into audit_events")]
    assert len(inserts) == 1
    params = inserts[0][1]
    assert params[1] == "rag_ingest"
    assert params[2] == "audit-blocked-0001"
    assert params[4] == "error"
    metadata = params[5].obj
    assert metadata == {"source_type": "url"}
    assert "127.0.0.1" not in str(metadata)
