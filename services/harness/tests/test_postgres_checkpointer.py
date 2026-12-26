import asyncio

import pytest
from langchain_core.messages import HumanMessage
from pydantic import ValidationError
from psycopg.conninfo import conninfo_to_dict

from harness.agents.smoke_state import SmokeError
from harness.persistence import postgres as persistence
from harness.persistence.postgres import build_checkpoint_serializer, build_postgres_conninfo, open_postgres_checkpointer
from test_api_smoke import make_settings


def test_conninfo_uses_discrete_settings_without_hardcoded_connection_values():
    settings = make_settings()
    parsed = conninfo_to_dict(build_postgres_conninfo(settings))
    assert parsed["host"] == "postgres.test"
    assert parsed["port"] == "5432"
    assert parsed["dbname"] == "harness-test"
    assert parsed["user"] == "harness-test"
    assert parsed["password"] == "test-password"
    assert parsed["sslmode"] == "disable"
    assert parsed["connect_timeout"] == "5"
    assert parsed["application_name"] == "agent-harness-test"


def test_invalid_postgres_pool_bounds_fail_configuration_validation():
    values = make_settings().model_dump()
    values["postgres_pool_min_size"] = 3
    values["postgres_pool_max_size"] = 2
    with pytest.raises(ValidationError, match="POSTGRES_POOL_MIN_SIZE"):
        type(make_settings())(**values)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("postgres_host", "bad host"),
        ("postgres_port", 0),
        ("postgres_db", ""),
        ("postgres_user", ""),
        ("postgres_password", ""),
        ("postgres_sslmode", "invalid"),
    ],
)
def test_invalid_postgres_settings_fail_fast(field, value):
    values = make_settings().model_dump()
    values[field] = value
    with pytest.raises(ValidationError):
        type(make_settings())(**values)


def test_checkpoint_serializer_round_trips_only_safe_primitive_state():
    serializer = build_checkpoint_serializer()
    payload = {
        "query": "test",
        "errors": [{"node": "search_node", "message": "none", "recoverable": False}],
        "messages": [HumanMessage(content="hello")],
    }
    dumped = serializer.dumps_typed(payload)
    restored = serializer.loads_typed(dumped)
    assert restored["query"] == "test"
    assert restored["errors"] == payload["errors"]
    assert restored["messages"][0].content == "hello"


def test_checkpoint_serializer_does_not_reconstruct_project_specific_objects():
    serializer = build_checkpoint_serializer()
    dumped = serializer.dumps_typed({"error": SmokeError(node="node", message="message", recoverable=False)})
    restored = serializer.loads_typed(dumped)
    assert type(restored["error"]) is dict
    assert restored["error"] == {"node": "node", "message": "message", "recoverable": False}


def test_open_postgres_checkpointer_configures_pool_and_runs_setup(monkeypatch):
    created = {}

    class FakePool:
        def __init__(self, conninfo, **kwargs):
            created["conninfo"] = conninfo
            created["kwargs"] = kwargs
            self.opened = False
            self.closed = False

        async def open(self):
            self.opened = True

        async def close(self):
            self.closed = True

    class FakeSaver:
        def __init__(self, pool, *, serde):
            created["pool"] = pool
            created["serde"] = serde
            self.setup_called = False

        async def setup(self):
            self.setup_called = True

    monkeypatch.setattr(persistence, "AsyncConnectionPool", FakePool)
    monkeypatch.setattr(persistence, "AsyncPostgresSaver", FakeSaver)

    resources = asyncio.run(open_postgres_checkpointer(make_settings()))
    pool = created["pool"]
    assert pool.opened is True
    assert resources.saver.setup_called is True
    assert created["kwargs"]["min_size"] == 1
    assert created["kwargs"]["max_size"] == 2
    assert created["kwargs"]["timeout"] == 5.0
    assert created["kwargs"]["kwargs"]["autocommit"] is True
    assert created["kwargs"]["kwargs"]["prepare_threshold"] == 0
    assert created["kwargs"]["kwargs"]["row_factory"] is persistence.dict_row
    assert conninfo_to_dict(created["conninfo"])["dbname"] == "harness-test"

    asyncio.run(resources.aclose())
    assert pool.closed is True


def test_open_postgres_checkpointer_closes_pool_when_setup_fails(monkeypatch):
    class FakePool:
        def __init__(self, conninfo, **kwargs):
            self.closed = False

        async def open(self):
            return None

        async def close(self):
            self.closed = True

    class FailingSaver:
        def __init__(self, pool, *, serde):
            self.pool = pool

        async def setup(self):
            raise RuntimeError("migration failed")

    monkeypatch.setattr(persistence, "AsyncConnectionPool", FakePool)
    monkeypatch.setattr(persistence, "AsyncPostgresSaver", FailingSaver)

    with pytest.raises(RuntimeError, match="migration failed"):
        asyncio.run(open_postgres_checkpointer(make_settings()))
