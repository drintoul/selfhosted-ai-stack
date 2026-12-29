from typing import Literal

from langgraph.graph import END, StateGraph

from harness.adapters.browser import BrowserAdapter
from harness.adapters.inference import InferenceAdapter
from harness.adapters.scraper import ScraperAdapter
from harness.adapters.search import SearchAdapter
from harness.agents.smoke_nodes import (
    make_error_node,
    make_extract_node,
    make_plan_node,
    make_search_node,
    make_success_node,
    make_synthesize_node,
)
from harness.agents.smoke_state import SmokeGraphState
from harness.policy.budgets import ExecutionBudget


def _route_after_search(state: SmokeGraphState) -> Literal["extract_node", "error_node"]:
    return "extract_node" if state.get("selected_url") is not None else "error_node"


def _route_after_extract(state: SmokeGraphState) -> Literal["synthesize_node", "error_node"]:
    return "synthesize_node" if state.get("extracted_content") else "error_node"


def _route_after_synthesize(state: SmokeGraphState) -> Literal["success_node", "error_node"]:
    return "success_node" if state.get("synthesis") else "error_node"


def build_smoke_graph(
    *,
    budget: ExecutionBudget,
    search_adapter: SearchAdapter,
    scraper_adapter: ScraperAdapter,
    browser_adapter: BrowserAdapter,
    inference_adapter: InferenceAdapter,
    checkpointer=None,
):
    builder = StateGraph(SmokeGraphState)
    builder.add_node("plan_node", make_plan_node(budget, inference_adapter))
    builder.add_node("search_node", make_search_node(budget, search_adapter))
    builder.add_node("extract_node", make_extract_node(budget, scraper_adapter, browser_adapter))
    builder.add_node("synthesize_node", make_synthesize_node(budget, inference_adapter))
    builder.add_node("success_node", make_success_node(budget))
    builder.add_node("error_node", make_error_node(budget))

    builder.set_entry_point("plan_node")
    builder.add_edge("plan_node", "search_node")
    builder.add_conditional_edges("search_node", _route_after_search)
    builder.add_conditional_edges("extract_node", _route_after_extract)
    builder.add_conditional_edges("synthesize_node", _route_after_synthesize)
    builder.add_edge("success_node", END)
    builder.add_edge("error_node", END)
    return builder.compile(checkpointer=checkpointer)
