import argparse
import asyncio
import re
import sys
import uuid

from harness.adapters.live import build_live_adapters
from harness.agents.smoke_graph import build_smoke_graph
from harness.agents.smoke_state import SmokeError, SmokeEvaluation, SmokeGraphState, SmokeRagHit, SmokeRunOutput, SmokeSourceDocument, SmokeStepTrace
from harness.config import Settings, load_settings
from harness.logging import correlation_id_context
from harness.persistence.postgres import open_postgres_checkpointer
from harness.policy.budgets import ExecutionBudget

_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")


def smoke_output_from_state(state: SmokeGraphState, budget: ExecutionBudget, thread_id: str) -> SmokeRunOutput:
    content = state.get("extracted_content") or ""
    return SmokeRunOutput(
        status=state.get("status") or "error",
        query=state["query"],
        correlation_id=state["correlation_id"],
        thread_id=thread_id,
        research_queries=list(state.get("research_queries", [])),
        planner_status=state.get("planner_status"),
        selected_url=state.get("selected_url"),
        selected_urls=list(state.get("selected_urls", [])),
        source_documents=[SmokeSourceDocument.model_validate(item) for item in state.get("source_documents", [])],
        source_adapter=state.get("source_adapter"),
        rag_hits=[
            SmokeRagHit(
                id=str(hit.get("id") or "unknown"),
                score=float(hit.get("score") or 0.0),
                text=str(hit.get("text") or "")[:2048],
                metadata=dict(hit.get("metadata") or {}),
            )
            for hit in state.get("rag_hits", [])
        ],
        rag_status=state.get("rag_status"),
        rag_hit_count=len(state.get("rag_hits", [])),
        synthesis=state.get("synthesis"),
        errors=[SmokeError.model_validate(item) for item in state.get("errors", [])],
        step_trace=[SmokeStepTrace.model_validate(item) for item in state.get("step_trace", [])],
        loop_count=int(state.get("loop_count") or 0),
        evaluations=[SmokeEvaluation.model_validate(item) for item in state.get("evaluations", [])],
        steps_used=budget.steps_used,
        search_result_count=len(state.get("search_results", [])),
        extracted_content_chars=len(content),
        extracted_content_preview=content[:1000],
    )


async def run_smoke(*, query: str, correlation_id: str, thread_id: str, settings: Settings, collection: str | None = None, search_adapter, scraper_adapter, browser_adapter, inference_adapter, vector_adapter, checkpointer=None, max_loops: int | None = None, max_steps: int | None = None, wall_clock_timeout_ms: int | None = None) -> SmokeRunOutput:
    effective_max_loops = settings.smoke_max_loops if max_loops is None else max(0, min(4, max_loops))
    budget = ExecutionBudget(
        max_steps=max_steps or settings.policy_max_steps,
        wall_clock_timeout_ms=wall_clock_timeout_ms or settings.policy_wall_clock_timeout_ms,
        crawl_cap=settings.policy_crawl_cap,
    )
    graph = build_smoke_graph(
        budget=budget,
        search_adapter=search_adapter,
        scraper_adapter=scraper_adapter,
        browser_adapter=browser_adapter,
        inference_adapter=inference_adapter,
        vector_adapter=vector_adapter,
        rag_limit=settings.smoke_rag_limit,
        rag_score_threshold=settings.smoke_rag_score_threshold,
        checkpointer=checkpointer,
    )
    initial_state: SmokeGraphState = {
        "query": query,
        "correlation_id": correlation_id,
        "collection": collection,
        "research_queries": [],
        "planner_status": None,
        "max_loops": effective_max_loops,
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
    result = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": thread_id}})
    return smoke_output_from_state(result, budget, thread_id)


def _correlation_id(value: str) -> str:
    if not _SAFE_CORRELATION_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("correlation ID must be 8-128 safe header characters")
    return value


def _query(value: str) -> str:
    if not 1 <= len(value) <= 512:
        raise argparse.ArgumentTypeError("query must be 1-512 characters")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the deterministic harness search/extract/synthesize smoke graph.")
    parser.add_argument("--query", required=True, type=_query)
    parser.add_argument("--correlation-id", type=_correlation_id, default=None)
    parser.add_argument("--thread-id", type=_correlation_id, default=None)
    return parser.parse_args(argv)


async def _amain(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    correlation_id = args.correlation_id or str(uuid.uuid4())
    thread_id = args.thread_id or str(uuid.uuid4())
    correlation_id_context.set(correlation_id)
    settings = load_settings()
    adapters = build_live_adapters(settings)
    checkpointer_resources = await open_postgres_checkpointer(settings)
    try:
        output = await run_smoke(
            query=args.query,
            correlation_id=correlation_id,
            thread_id=thread_id,
            settings=settings,
            search_adapter=adapters.search,
            scraper_adapter=adapters.scraper,
            browser_adapter=adapters.browser,
            inference_adapter=adapters.inference,
            vector_adapter=adapters.vector,
            checkpointer=checkpointer_resources.saver,
        )
    finally:
        await adapters.aclose()
        await checkpointer_resources.aclose()
    print(output.model_dump_json(indent=2))
    return 0 if output.status == "ok" else 2


def main() -> None:
    raise SystemExit(asyncio.run(_amain()))


if __name__ == "__main__":
    main()
