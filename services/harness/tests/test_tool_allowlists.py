import pytest

from harness.policy.tools import DEFAULT_TOOL_ALLOWLISTS, ToolNotAllowedError, assert_tools_allowed


def test_empty_allowlist_accepts_no_tools():
    assert_tools_allowed("input_policy", [])


def test_requested_tool_is_denied_by_default():
    with pytest.raises(ToolNotAllowedError, match="search"):
        assert_tools_allowed("input_policy", ["search"])


def test_unknown_node_is_denied():
    with pytest.raises(ToolNotAllowedError, match="no tool allowlist"):
        assert_tools_allowed("unknown", [])


def test_explicit_allowlist_controls_tools():
    allowlists = {"research": frozenset({"search"})}
    assert_tools_allowed("research", ["search"], allowlists)
    with pytest.raises(ToolNotAllowedError, match="scrape"):
        assert_tools_allowed("research", ["scrape"], allowlists)


def test_default_allowlists_are_immutable():
    with pytest.raises(TypeError):
        DEFAULT_TOOL_ALLOWLISTS["input_policy"] = frozenset({"search"})
