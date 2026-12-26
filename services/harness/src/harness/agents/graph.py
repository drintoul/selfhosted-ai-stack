from langgraph.graph import END, StateGraph

from harness.agents.nodes import make_finalize_node, make_input_policy_node
from harness.agents.state import HarnessState
from harness.policy.budgets import ExecutionBudget


def build_harness_graph(budget: ExecutionBudget, *, checkpointer=None):
    builder = StateGraph(HarnessState)
    builder.add_node("input_policy", make_input_policy_node(budget))
    builder.add_node("finalize", make_finalize_node(budget))
    builder.set_entry_point("input_policy")
    builder.add_edge("input_policy", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)
