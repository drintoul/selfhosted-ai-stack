import logging
import uuid

import pytest
from mcp.client import Client
from mcp.shared.exceptions import MCPError

from mcp_server.harness_client import HarnessClientError, HarnessClientTimeout
from mcp_server.server import RUN_AGENT_SMOKE_TOOL, build_mcp_server
from tests.helpers import HarnessStub, ResponseStub, VALID_CORRELATION_ID, VALID_THREAD_ID


async def call_tool(harness: HarnessStub, arguments: dict, **client_kwargs):
    server = build_mcp_server(harness)
    async with Client(server, mode="legacy", **client_kwargs) as client:
        return await client.call_tool(RUN_AGENT_SMOKE_TOOL, arguments)


@pytest.mark.anyio
async def test_tool_list_exposes_exactly_one_closed_schema_tool():
    server = build_mcp_server(HarnessStub())
    async with Client(server, mode="legacy") as client:
        tools = await client.list_tools()
    assert [tool.name for tool in tools.tools] == [RUN_AGENT_SMOKE_TOOL]
    schema = tools.tools[0].input_schema
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["query"]
    assert set(schema["properties"]) == {"query", "thread_id", "correlation_id"}
    assert schema["properties"]["query"]["minLength"] == 1
    assert schema["properties"]["query"]["maxLength"] == 512
    assert "pattern" in str(schema["properties"]["correlation_id"])
    assert "pattern" in str(schema["properties"]["thread_id"])


@pytest.mark.anyio
async def test_happy_path_returns_structured_output_and_propagates_supplied_ids():
    harness = HarnessStub()
    result = await call_tool(
        harness,
        {"query": "example domain", "thread_id": VALID_THREAD_ID, "correlation_id": VALID_CORRELATION_ID},
    )
    assert result.is_error is False
    assert result.structured_content["status"] == "ok"
    assert result.structured_content["query"] == "example domain"
    assert result.structured_content["correlation_id"] == VALID_CORRELATION_ID
    assert result.structured_content["thread_id"] == VALID_THREAD_ID
    assert result.structured_content["step_trace"][0]["node"] == "search_node"
    assert harness.smoke_calls == [
        {
            "payload": {
                "query": "example domain",
                "correlation_id": VALID_CORRELATION_ID,
                "thread_id": VALID_THREAD_ID,
            },
            "correlation_id": VALID_CORRELATION_ID,
        }
    ]


@pytest.mark.anyio
async def test_omitted_correlation_id_is_generated_and_propagated_to_payload_and_header():
    harness = HarnessStub()
    result = await call_tool(harness, {"query": "example domain"})
    assert result.is_error is False
    assert len(harness.smoke_calls) == 1
    call = harness.smoke_calls[0]
    generated = call["correlation_id"]
    uuid.UUID(generated)
    assert call["payload"]["correlation_id"] == generated
    assert "thread_id" not in call["payload"]
    assert result.structured_content["correlation_id"] == generated


@pytest.mark.anyio
async def test_supplied_thread_id_is_forwarded_and_omitted_thread_id_is_not():
    with_thread = HarnessStub()
    result = await call_tool(with_thread, {"query": "q", "thread_id": VALID_THREAD_ID, "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is False
    assert with_thread.smoke_calls[0]["payload"]["thread_id"] == VALID_THREAD_ID

    without_thread = HarnessStub()
    result = await call_tool(without_thread, {"query": "q", "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is False
    assert "thread_id" not in without_thread.smoke_calls[0]["payload"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"query": "", "correlation_id": VALID_CORRELATION_ID},
        {"query": "x" * 513, "correlation_id": VALID_CORRELATION_ID},
        {"query": "q", "correlation_id": "bad"},
        {"query": "q", "correlation_id": "invalid correlation"},
        {"query": "q", "thread_id": "bad", "correlation_id": VALID_CORRELATION_ID},
    ],
)
async def test_invalid_inputs_are_rejected_before_upstream_call(arguments):
    harness = HarnessStub()
    result = await call_tool(harness, arguments)
    assert result.is_error is True
    assert harness.smoke_calls == []


@pytest.mark.anyio
async def test_extra_arguments_are_protocol_errors_and_never_reach_upstream():
    harness = HarnessStub()
    server = build_mcp_server(harness)
    async with Client(server, mode="legacy") as client:
        with pytest.raises(MCPError) as exc_info:
            await client.call_tool(
                RUN_AGENT_SMOKE_TOOL,
                {"query": "q", "correlation_id": VALID_CORRELATION_ID, "extra": True},
            )
    assert exc_info.value.code == -32602
    assert "Extra tool arguments" in exc_info.value.message
    assert harness.smoke_calls == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("exception", "expected_message"),
    [
        (HarnessClientTimeout("raw timeout http://internal-upstream"), "harness execution timed out"),
        (HarnessClientError("raw transport http://internal-upstream"), "harness execution unavailable"),
    ],
)
async def test_upstream_timeout_and_transport_errors_are_sanitized(exception, expected_message):
    harness = HarnessStub(smoke_exception=exception)
    result = await call_tool(harness, {"query": "q", "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is True
    text = result.content[0].text
    assert expected_message in text
    assert "internal-upstream" not in text
    assert "raw timeout" not in text
    assert "raw transport" not in text


@pytest.mark.anyio
async def test_unexpected_upstream_status_is_sanitized():
    harness = HarnessStub(response=ResponseStub(status_code=503, payload={"detail": "raw backend detail"}))
    result = await call_tool(harness, {"query": "q", "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is True
    assert "harness execution failed" in result.content[0].text
    assert "raw backend detail" not in result.content[0].text


@pytest.mark.anyio
async def test_malformed_upstream_json_is_sanitized():
    harness = HarnessStub(response=ResponseStub(status_code=200, malformed_json=True))
    result = await call_tool(harness, {"query": "q", "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is True
    assert "harness returned malformed execution result" in result.content[0].text


@pytest.mark.anyio
async def test_schema_invalid_upstream_payload_is_sanitized():
    harness = HarnessStub(response=ResponseStub(status_code=200, payload={"status": "ok"}))
    result = await call_tool(harness, {"query": "q", "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is True
    assert "harness returned malformed execution result" in result.content[0].text


@pytest.mark.anyio
async def test_mismatched_upstream_correlation_id_is_rejected():
    harness = HarnessStub(mismatch_correlation=True)
    result = await call_tool(harness, {"query": "q", "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is True
    assert "harness returned mismatched correlation ID" in result.content[0].text


@pytest.mark.anyio
async def test_tool_logs_do_not_include_query_or_secret_material(caplog):
    secret_query = "sensitive query body must not be logged"
    harness = HarnessStub()
    caplog.set_level(logging.INFO, logger="mcp_server.server")
    result = await call_tool(harness, {"query": secret_query, "correlation_id": VALID_CORRELATION_ID})
    assert result.is_error is False
    records = [record for record in caplog.records if record.getMessage() == "mcp request completed"]
    assert records
    tool_record = next(record for record in records if getattr(record, "structured_fields", {}).get("tool_name") == RUN_AGENT_SMOKE_TOOL)
    fields = tool_record.structured_fields
    assert fields["mcp_method"] == "tools/call"
    assert fields["outcome"] == "success"
    assert "latency_ms" in fields
    combined = caplog.text + repr([vars(record) for record in caplog.records])
    assert secret_query not in combined
    assert "authorization" not in combined.lower()
    assert "bearer" not in combined.lower()
