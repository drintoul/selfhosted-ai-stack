"""Durable asynchronous smoke-run registry.

Runs execute as asyncio tasks inside the harness process, keyed by a UUID run
ID and durably recorded in the `agent_runs` PostgreSQL table. Progress is
streamed from the graph after every superstep into the row's progress column,
so polling clients see node-level step traces while a run is in flight. Rows
survive process restarts: runs still marked "running" at startup are resumed
from their latest LangGraph checkpoint when one exists, or marked interrupted.
"""

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from psycopg.types.json import Jsonb

from harness.agents.smoke_graph import build_smoke_graph
from harness.agents.smoke_state import SmokeRunOutput, SmokeRunSubmitRequest
from harness.config import Settings
from harness.policy.budgets import ExecutionBudget
from harness.observability.langfuse import build_emitter
from harness.smoke import smoke_output_from_state

logger = logging.getLogger(__name__)

RUNS_SCHEMA_STATEMENTS = (
    """
    create table if not exists agent_runs (
        run_id uuid primary key,
        status text not null,
        query text not null,
        thread_id text not null,
        correlation_id text not null,
        options jsonb not null default '{}'::jsonb,
        progress jsonb not null default '{}'::jsonb,
        result jsonb null,
        error text null,
        created_at timestamptz not null default now(),
        started_at timestamptz null,
        finished_at timestamptz null
    )
    """,
    "create index if not exists agent_runs_status_idx on agent_runs (status)",
    "create index if not exists agent_runs_created_at_idx on agent_runs (created_at desc)",
)

_PROGRESS_STEP_TRACE_CAP = 128


async def ensure_runs_schema(pool) -> None:
    async with pool.connection() as connection:
        for statement in RUNS_SCHEMA_STATEMENTS:
            await connection.execute(statement)


def effective_run_options(settings: Settings, options) -> dict[str, int]:
    """Resolve per-run option overrides bounded by server-side caps."""
    return {
        "max_loops": max(0, min(4, options.max_loops if options and options.max_loops is not None else settings.smoke_max_loops)),
        "max_steps": max(4, min(settings.runs_max_steps_cap, options.max_steps if options and options.max_steps is not None else settings.runs_default_max_steps)),
        "wall_clock_timeout_ms": max(10000, min(settings.runs_wall_clock_cap_ms, options.wall_clock_timeout_ms if options and options.wall_clock_timeout_ms is not None else settings.runs_default_wall_clock_ms)),
    }


def build_initial_state(query: str, correlation_id: str, max_loops: int, collection: str | None = None) -> dict[str, Any]:
    return {
        "query": query,
        "correlation_id": correlation_id,
        "collection": collection,
        "research_queries": [],
        "planner_status": None,
        "max_loops": max_loops,
        "loop_count": 0,
        "tried_queries": [],
        "failed_urls": [],
        "evaluations": [],
        "search_results": [],
        "selected_url": None,
        "selected_urls": [],
        "selected_sources": [],
        "extracted_content": None,
        "source_documents": [],
        "source_adapter": None,
        "rag_hits": [],
        "rag_status": None,
        "synthesis": None,
        "errors": [],
        "step_trace": [],
        "status": None,
    }


def progress_payload(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "step_trace": list(state.get("step_trace") or [])[-_PROGRESS_STEP_TRACE_CAP:],
        "loop_count": int(state.get("loop_count") or 0),
    }


@dataclass
class RunRegistry:
    """Owns run records, the concurrency semaphore, and in-flight tasks."""

    settings: Settings
    adapters: Any
    checkpointer: Any
    pool: Any
    tasks: dict[str, asyncio.Task] = field(default_factory=dict)
    semaphore: asyncio.Semaphore | None = None
    emitter: Any = None

    def __post_init__(self) -> None:
        self.semaphore = asyncio.Semaphore(self.settings.runs_max_concurrent)
        if self.emitter is None:
            self.emitter = build_emitter(self.settings)

    async def insert_run(self, *, run_id: str, payload: SmokeRunSubmitRequest, thread_id: str, options: dict[str, int]) -> None:
        async with self.pool.connection() as connection:
            await connection.execute(
                """
                insert into agent_runs (run_id, status, query, thread_id, correlation_id, options, started_at)
                values (%s, 'running', %s, %s, %s, %s, now())
                """,
                (run_id, payload.query, thread_id, payload.correlation_id, Jsonb(options)),
            )

    async def update_progress(self, run_id: str, state: dict[str, Any]) -> None:
        try:
            async with self.pool.connection() as connection:
                await connection.execute(
                    "update agent_runs set progress = %s where run_id = %s",
                    (Jsonb(progress_payload(state)), run_id),
                )
        except Exception:
            logger.warning("run progress update failed", extra={"structured_fields": {"run_id": run_id}})

    async def finish_run(self, run_id: str, *, status: str, result: SmokeRunOutput | None, error: str | None) -> None:
        async with self.pool.connection() as connection:
            await connection.execute(
                "update agent_runs set status = %s, result = %s, error = %s, finished_at = now() where run_id = %s",
                (status, Jsonb(result.model_dump(mode="json")) if result is not None else None, error, run_id),
            )

    async def load_run(self, run_id: str) -> dict[str, Any] | None:
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                """
                select run_id::text as run_id, status, query, thread_id, correlation_id, options, progress, result, error,
                       to_char(created_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as created_at,
                       to_char(started_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as started_at,
                       to_char(finished_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as finished_at
                from agent_runs where run_id = %s
                """,
                (run_id,),
            )
            return await cursor.fetchone()

    async def running_rows(self) -> list[dict[str, Any]]:
        async with self.pool.connection() as connection:
            cursor = await connection.execute(
                "select run_id::text as run_id, query, thread_id, correlation_id, options from agent_runs where status = 'running' order by created_at asc limit 32"
            )
            return list(await cursor.fetchall())

    async def execute(self, run_id: str, *, query: str, correlation_id: str, thread_id: str, options: dict[str, int], resume: bool, collection: str | None = None) -> None:
        """Stream one run to completion, persisting progress and the final result."""
        assert self.semaphore is not None
        async with self.semaphore:
            if self.emitter.enabled:
                self.emitter.emit_trace(
                    trace_id=correlation_id,
                    name="agent-run",
                    input_text=query,
                    metadata={"run_id": run_id, "thread_id": thread_id, "resume": resume},
                )
            budget = ExecutionBudget(
                max_steps=options["max_steps"],
                wall_clock_timeout_ms=options["wall_clock_timeout_ms"],
                crawl_cap=self.settings.policy_crawl_cap,
            )
            graph = build_smoke_graph(
                budget=budget,
                search_adapter=self.adapters.search,
                scraper_adapter=self.adapters.scraper,
                browser_adapter=self.adapters.browser,
                inference_adapter=self.adapters.inference,
                vector_adapter=self.adapters.vector,
                rag_limit=self.settings.smoke_rag_limit,
                rag_score_threshold=self.settings.smoke_rag_score_threshold,
                checkpointer=self.checkpointer,
            )
            config = {"configurable": {"thread_id": thread_id}}
            stream_input = None if resume else build_initial_state(query, correlation_id, options["max_loops"], collection)
            final_state: dict[str, Any] | None = None
            try:
                async for state in graph.astream(stream_input, config=config, stream_mode="values"):
                    final_state = state
                    await self.update_progress(run_id, state)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("run execution failed", extra={"structured_fields": {"run_id": run_id, "reason": str(exc)[:300]}})
                try:
                    await self.finish_run(run_id, status="error", result=None, error=f"graph execution failed: {str(exc)[:500]}")
                except Exception:
                    logger.warning("run failure persistence failed", extra={"structured_fields": {"run_id": run_id}})
                return

            if final_state is None and resume:
                try:
                    snapshot = await graph.aget_state(config)
                    if snapshot is not None and getattr(snapshot, "values", None):
                        final_state = dict(snapshot.values)
                except Exception:
                    logger.warning("run resume state snapshot failed", extra={"structured_fields": {"run_id": run_id}})
            if final_state is None:
                await self.finish_run(run_id, status="error", result=None, error="graph produced no state")
                return
            try:
                result = smoke_output_from_state(final_state, budget, thread_id)
                await self.finish_run(run_id, status=result.status, result=result, error=None if result.status == "ok" else "run completed with terminal error")
                if self.emitter.enabled:
                    self.emitter.emit_trace(
                        trace_id=correlation_id,
                        name="agent-run",
                        output_text=result.synthesis or "",
                        metadata={
                            "run_id": run_id,
                            "status": result.status,
                            "loop_count": result.loop_count,
                            "steps_used": result.steps_used,
                            "source_count": len(result.source_documents or []),
                            "error_count": len(result.errors or []),
                        },
                    )
            except Exception as exc:
                logger.warning("run result persistence failed", extra={"structured_fields": {"run_id": run_id, "reason": str(exc)[:300]}})

    async def submit(self, payload: SmokeRunSubmitRequest) -> tuple[str, str]:
        run_id = str(uuid.uuid4())
        thread_id = payload.thread_id or str(uuid.uuid4())
        options = effective_run_options(self.settings, payload.options)
        await self.insert_run(run_id=run_id, payload=payload, thread_id=thread_id, options=options)
        task = asyncio.create_task(
            self.execute(run_id, query=payload.query, correlation_id=payload.correlation_id, thread_id=thread_id, options=options, resume=False, collection=payload.collection)
        )
        self.tasks[run_id] = task
        task.add_done_callback(lambda _: self.tasks.pop(run_id, None))
        return run_id, thread_id

    async def recover_interrupted(self) -> None:
        """Resume or terminate runs left in 'running' state by a process restart."""
        try:
            rows = await self.running_rows()
        except Exception:
            logger.warning("run recovery scan failed")
            return
        for row in rows:
            run_id = str(row["run_id"])
            thread_id = str(row["thread_id"])
            options_raw = row.get("options") or {}
            if isinstance(options_raw, str):
                try:
                    options_raw = json.loads(options_raw)
                except json.JSONDecodeError:
                    options_raw = {}
            options = {
                "max_loops": int(options_raw.get("max_loops") or self.settings.smoke_max_loops),
                "max_steps": int(options_raw.get("max_steps") or self.settings.runs_default_max_steps),
                "wall_clock_timeout_ms": int(options_raw.get("wall_clock_timeout_ms") or self.settings.runs_default_wall_clock_ms),
            }
            has_checkpoint = False
            try:
                checkpoint = await self.checkpointer.aget_tuple({"configurable": {"thread_id": thread_id}})
                has_checkpoint = checkpoint is not None
            except Exception:
                logger.warning("run recovery checkpoint probe failed", extra={"structured_fields": {"run_id": run_id}})
            if not has_checkpoint:
                try:
                    await self.finish_run(run_id, status="interrupted", result=None, error="harness restarted before the run reached its first checkpoint")
                except Exception:
                    logger.warning("run interruption persistence failed", extra={"structured_fields": {"run_id": run_id}})
                continue
            logger.info("resuming interrupted run from checkpoint", extra={"structured_fields": {"run_id": run_id, "thread_id": thread_id}})
            task = asyncio.create_task(
                self.execute(run_id, query=str(row["query"]), correlation_id=str(row["correlation_id"]), thread_id=thread_id, options=options, resume=True)
            )
            self.tasks[run_id] = task
            task.add_done_callback(lambda _: self.tasks.pop(run_id, None))

    async def aclose(self) -> None:
        for task in list(self.tasks.values()):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
