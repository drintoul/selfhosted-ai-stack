from collections.abc import Callable

from langchain_core.messages import AIMessage

from harness.agents.state import HarnessState
from harness.policy.budgets import ExecutionBudget
from harness.policy.tools import assert_tools_allowed


def make_input_policy_node(budget: ExecutionBudget) -> Callable[[HarnessState], dict]:
    def input_policy(state: HarnessState) -> dict:
        budget.consume_step()
        assert_tools_allowed("input_policy", state.get("requested_tools", []))
        return {"steps_used": budget.steps_used}

    return input_policy


def make_finalize_node(budget: ExecutionBudget) -> Callable[[HarnessState], dict]:
    def finalize(state: HarnessState) -> dict:
        budget.consume_step()
        prompt = state["messages"][-1].content
        response = AIMessage(content=f"Harness received input without invoking external adapters: {prompt}")
        return {
            "messages": [*state["messages"], response],
            "steps_used": budget.steps_used,
        }

    return finalize
