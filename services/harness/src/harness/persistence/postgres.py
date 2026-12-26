from dataclasses import dataclass

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from harness.config import Settings


def build_postgres_conninfo(settings: Settings) -> str:
    """Build escaped PostgreSQL connection information from discrete settings.

    The returned value is sensitive because it contains the configured password.
    It must never be logged or included in API responses.
    """

    return make_conninfo(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user=settings.postgres_user,
        password=settings.postgres_password,
        sslmode=settings.postgres_sslmode,
        connect_timeout=max(1, settings.postgres_connect_timeout_ms // 1000),
        application_name=settings.postgres_application_name,
    )


def build_checkpoint_serializer() -> JsonPlusSerializer:
    """Build a strict checkpoint serializer.

    Graph state is intentionally limited to primitives and LangChain/LangGraph
    safe built-in types. Project-specific Pydantic objects are converted to JSON
    dictionaries before entering graph state, so no project module needs to be
    reconstruction-allowlisted here.
    """

    return JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=None)


@dataclass
class PostgresCheckpointerResources:
    pool: AsyncConnectionPool
    saver: AsyncPostgresSaver

    async def aclose(self) -> None:
        await self.pool.close()


async def open_postgres_checkpointer(settings: Settings) -> PostgresCheckpointerResources:
    conninfo = build_postgres_conninfo(settings)
    pool = AsyncConnectionPool(
        conninfo,
        min_size=settings.postgres_pool_min_size,
        max_size=settings.postgres_pool_max_size,
        timeout=settings.postgres_pool_timeout_ms / 1000,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
        },
        open=False,
    )
    await pool.open()
    try:
        saver = AsyncPostgresSaver(pool, serde=build_checkpoint_serializer())
        await saver.setup()
    except Exception:
        await pool.close()
        raise
    return PostgresCheckpointerResources(pool=pool, saver=saver)
