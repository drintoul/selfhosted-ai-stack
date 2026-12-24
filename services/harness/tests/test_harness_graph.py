from langchain_core.messages import HumanMessage

from harness.agents.graph import build_harness_graph
from harness.policy.budgets import ExecutionBudget


def test_minimal_graph_invocation_uses_two_budgeted_steps():
    budget = ExecutionBudget(max_steps=2, wall_clock_timeout_ms=1000, crawl_cap=1)
    graph = build_harness_graph(budget)
    result = graph.invoke(
        {
            "messages": [HumanMessage(content="hello")],
            "requested_tools": [],
            "steps_used": 0,
        }
    )
    assert result["steps_used"] == 2
    assert budget.steps_used == 2
    assert "without invoking external adapters" in result["messages"][-1].content
