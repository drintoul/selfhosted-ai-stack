from typing import Literal

from langgraph.graph import END, StateGraph

from harness.adapters.browser import BrowserAdapter
from harness.adapters.inference import InferenceAdapter
from harness.adapters.scraper import ScraperAdapter
from harness.adapters.search import SearchAdapter
from harness.adapters.vector import VectorAdapter
from harness.agents.smoke_nodes import (
    make_error_node,
    make_evaluate_node,
    make_extract_node,
    make_plan_node,
    make_retrieve_node,
    make_search_node,
    make_success_node,
    make_synthesize_node,
)
from harness.agents.smoke_state import SmokeGraphState
from harness.policy.budgets import ExecutionBudget


def _route_after_search(state: SmokeGraphState) -> Literal["extract_node", "evaluate_node"]:
    if state.get("selected_url") is not None:
        return "extract_node"
    return "evaluate_node"


def _route_after_evaluate(state: SmokeGraphState) -> Literal["search_node", "synthesize_node", "error_node"]:
    if state.get("budget_exhausted"):
        return "synthesize_node" if (state.get("extracted_content") or state.get("rag_hits")) else "error_node"
    evaluations = state.get("evaluations") or []
    if evaluations and evaluations[-1].get("outcome") == "loop":
        return "search_node"
    if state.get("extracted_content") or state.get("rag_hits"):
        return "synthesize_node"
    return "error_node"


def _route_after_synthesize(state: SmokeGraphState) -> Literal["success_node", "error_node"]:
    return "success_node" if state.get("synthesis") else "error_node"


def build_smoke_graph(
    *,
    budget: ExecutionBudget,
    search_adapter: SearchAdapter,
    scraper_adapter: ScraperAdapter,
    browser_adapter: BrowserAdapter,
    inference_adapter: InferenceAdapter,
    vector_adapter: VectorAdapter,
    rag_limit: int = 5,
    rag_score_threshold: float = 0.45,
    checkpointer=None,
):
    builder = StateGraph(SmokeGraphState)
    builder.add_node("plan_node", make_plan_node(budget, inference_adapter))
    builder.add_node("retrieve_node", make_retrieve_node(budget, vector_adapter, limit=rag_limit, score_threshold=rag_score_threshold))
    builder.add_node("search_node", make_search_node(budget, search_adapter))
    builder.add_node("extract_node", make_extract_node(budget, scraper_adapter, browser_adapter))
    builder.add_node("evaluate_node", make_evaluate_node(budget, inference_adapter))
    builder.add_node("synthesize_node", make_synthesize_node(budget, inference_adapter))
    builder.add_node("success_node", make_success_node(budget))
    builder.add_node("error_node", make_error_node(budget))

    builder.set_entry_point("plan_node")
    builder.add_edge("plan_node", "retrieve_node")
    builder.add_edge("retrieve_node", "search_node")
    builder.add_conditional_edges("search_node", _route_after_search)
    builder.add_edge("extract_node", "evaluate_node")
    builder.add_conditional_edges("evaluate_node", _route_after_evaluate)
    builder.add_conditional_edges("synthesize_node", _route_after_synthesize)
    builder.add_edge("success_node", END)
    builder.add_edge("error_node", END)
    return builder.compile(checkpointer=checkpointer)
