import logging
import uuid

from fastapi import APIRouter, HTTPException, Request
from langchain_core.messages import HumanMessage

from harness.agents.graph import build_harness_graph
from harness.agents.smoke_graph import build_smoke_graph
from harness.agents.smoke_state import SmokeInvokeRequest, SmokeRunOutput
from harness.agents.state import AgentInvokeRequest, AgentInvokeResponse
from harness.logging import current_correlation_id
from harness.policy.budgets import BudgetExceeded, ExecutionBudget
from harness.policy.tools import ToolNotAllowedError
from harness.smoke import run_smoke

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request) -> dict[str, object]:
    settings = request.app.state.settings
    probe_budget = ExecutionBudget(
        max_steps=settings.policy_max_steps,
        wall_clock_timeout_ms=settings.policy_wall_clock_timeout_ms,
        crawl_cap=settings.policy_crawl_cap,
    )
    build_harness_graph(probe_budget, checkpointer=request.app.state.checkpointer)
    build_smoke_graph(
        budget=probe_budget,
        search_adapter=request.app.state.search_adapter,
        scraper_adapter=request.app.state.scraper_adapter,
        browser_adapter=request.app.state.browser_adapter,
        inference_adapter=request.app.state.inference_adapter,
        checkpointer=request.app.state.checkpointer,
    )
    return {
        "status": "ready",
        "graph": "compiled",
        "smoke_graph": "compiled",
        "inference_adapter": "configured_not_probed",
        "search_adapter": "configured_not_probed",
        "scraper_adapter": "configured_not_probed",
        "browser_adapter": "configured_not_probed",
        "postgres_checkpointer": "configured",
        "vector_adapter": "configured_not_probed",
    }


@router.post("/v1/agent/invoke", response_model=AgentInvokeResponse)
async def invoke_agent(payload: AgentInvokeRequest, request: Request) -> AgentInvokeResponse:
    settings = request.app.state.settings
    budget = ExecutionBudget(
        max_steps=settings.policy_max_steps,
        wall_clock_timeout_ms=settings.policy_wall_clock_timeout_ms,
        crawl_cap=settings.policy_crawl_cap,
    )
    graph = build_harness_graph(budget, checkpointer=request.app.state.checkpointer)
    initial_state = {
        "messages": [HumanMessage(content=payload.input)],
        "requested_tools": payload.requested_tools,
        "steps_used": 0,
    }
    try:
        thread_id = payload.thread_id or str(uuid.uuid4())
        result = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": thread_id}})
    except ToolNotAllowedError as exc:
        logger.info("tool rejected", extra={"structured_fields": {"reason": str(exc)}})
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except BudgetExceeded as exc:
        logger.info("budget exceeded", extra={"structured_fields": {"reason": str(exc)}})
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    final_message = result["messages"][-1]
    return AgentInvokeResponse(
        status="ok",
        correlation_id=current_correlation_id(),
        thread_id=thread_id,
        steps_used=result["steps_used"],
        output=str(final_message.content),
        tools_used=[],
    )

@router.post("/v1/agent/smoke", response_model=SmokeRunOutput)
async def invoke_smoke_graph(payload: SmokeInvokeRequest, request: Request) -> SmokeRunOutput:
    settings = request.app.state.settings
    if current_correlation_id() != payload.correlation_id:
        raise HTTPException(status_code=400, detail="correlation ID header and payload must match")
    thread_id = payload.thread_id or str(uuid.uuid4())
    return await run_smoke(
        query=payload.query,
        correlation_id=payload.correlation_id,
        thread_id=thread_id,
        settings=settings,
        search_adapter=request.app.state.search_adapter,
        scraper_adapter=request.app.state.scraper_adapter,
        browser_adapter=request.app.state.browser_adapter,
        inference_adapter=request.app.state.inference_adapter,
        checkpointer=request.app.state.checkpointer,
    )
