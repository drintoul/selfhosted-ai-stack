import uuid
from typing import Any

from psycopg.types.json import Jsonb

SENSITIVE_METADATA_KEYS = {"query", "text", "prompt", "input", "output", "body", "url", "source_url", "content", "document", "response", "token", "api_key", "password", "secret", "authorization", "bearer", "cookie"}


def sanitize_audit_metadata(value):
    if isinstance(value, dict):
        return {key: sanitize_audit_metadata(item) for key, item in value.items() if str(key).lower() not in SENSITIVE_METADATA_KEYS}
    if isinstance(value, list):
        return [sanitize_audit_metadata(item) for item in value]
    return value

AUDIT_SCHEMA_STATEMENTS = (
    """
    create table if not exists audit_events (
        id uuid primary key,
        event_type text not null,
        correlation_id text not null,
        thread_id text null,
        status text not null,
        event_metadata jsonb not null default '{}'::jsonb,
        created_at timestamptz not null default now()
    )
    """,
    "create index if not exists audit_events_created_at_idx on audit_events (created_at desc)",
    "create index if not exists audit_events_correlation_id_idx on audit_events (correlation_id)",
    "create index if not exists audit_events_thread_id_idx on audit_events (thread_id)",
)


async def ensure_audit_schema(pool) -> None:
    async with pool.connection() as connection:
        for statement in AUDIT_SCHEMA_STATEMENTS:
            await connection.execute(statement)


async def write_audit_event(
    pool,
    *,
    event_type: str,
    correlation_id: str,
    thread_id: str | None,
    status: str,
    metadata: dict[str, Any],
) -> None:
    async with pool.connection() as connection:
        await connection.execute(
            """
            insert into audit_events (id, event_type, correlation_id, thread_id, status, event_metadata)
            values (%s, %s, %s, %s, %s, %s)
            """,
            (str(uuid.uuid4()), event_type, correlation_id, thread_id, status, Jsonb(metadata)),
        )


async def query_audit_events(
    pool,
    *,
    limit: int,
    event_type: str | None = None,
    thread_id: str | None = None,
    correlation_id: str | None = None,
) -> list[dict[str, Any]]:
    clauses = []
    params: list[Any] = []
    for column, value in (("event_type", event_type), ("thread_id", thread_id), ("correlation_id", correlation_id)):
        if value is not None:
            clauses.append(f"{column} = %s")
            params.append(value)
    where = " where " + " and ".join(clauses) if clauses else ""
    params.append(limit)
    async with pool.connection() as connection:
        cursor = await connection.execute(
            """
            select id::text, event_type, correlation_id, thread_id, status, event_metadata as metadata, created_at
            from audit_events
            """
            + where
            + " order by created_at desc limit %s",
            tuple(params),
        )
        rows = await cursor.fetchall()
    sanitized = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("metadata"), dict):
            row = dict(row)
            row["metadata"] = sanitize_audit_metadata(row["metadata"])
        sanitized.append(row)
    return sanitized
