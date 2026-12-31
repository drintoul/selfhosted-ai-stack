from types import MappingProxyType
from typing import Mapping


class ToolNotAllowedError(PermissionError):
    """A LangGraph node requested a tool outside its explicit allowlist."""


DEFAULT_TOOL_ALLOWLISTS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "input_policy": frozenset(),
        "finalize": frozenset(),
        "plan_node": frozenset({"inference"}),
        "retrieve_node": frozenset({"vector"}),
        "search_node": frozenset({"search"}),
        "extract_node": frozenset({"scrape", "browser"}),
        "evaluate_node": frozenset({"inference"}),
        "synthesize_node": frozenset({"inference"}),
        "success_node": frozenset(),
        "error_node": frozenset(),
    }
)


def assert_tools_allowed(
    node_name: str,
    requested_tools: list[str] | tuple[str, ...] | frozenset[str] | set[str],
    allowlists: Mapping[str, frozenset[str]] = DEFAULT_TOOL_ALLOWLISTS,
) -> None:
    if node_name not in allowlists:
        raise ToolNotAllowedError(f"node {node_name!r} has no tool allowlist")
    allowed = allowlists[node_name]
    denied = sorted(set(requested_tools) - allowed)
    if denied:
        raise ToolNotAllowedError(f"tools denied for node {node_name!r}: {', '.join(denied)}")
