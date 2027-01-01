import logging
import uuid

import pytest
from mcp.client import Client
from mcp.shared.exceptions import MCPError

from mcp_server.harness_client import HarnessClientError, HarnessClientTimeout
from mcp_server.server import RAG_INGEST_TOOL, RAG_SEARCH_TOOL, RUN_AGENT_SMOKE_TOOL, RUN_AGENT_STATUS_TOOL, RUN_AGENT_SUBMIT_TOOL, build_mcp_server
from tests.helpers import HarnessStub, ResponseStub, VALID_CORRELATION_ID, VALID_RUN_ID, VALID_THREAD_ID


async def call_tool(harness: HarnessStub, arguments: dict, tool_name=RUN_AGENT_SMOKE_TOOL, **client_kwargs):
    server = build_mcp_server(harness)
    async with Client(server, mode="legacy", **client_kwargs) as client:
        return await client.call_tool(tool_name, arguments)


@pytest.mark.anyio
async def test_tool_list_exposes_exactly_five_closed_schema_tools():
    server = build_mcp_server(HarnessStub())
    async with Client(server, mode="legacy") as client:
        tools = await client.list_tools()
    assert [tool.name for tool in tools.tools] == [RUN_AGENT_SMOKE_TOOL, RUN_AGENT_SUBMIT_TOOL, RUN_AGENT_STATUS_TOOL, RAG_INGEST_TOOL, RAG_SEARCH_TOOL]
    by_name = {tool.name: tool.input_schema for tool in tools.tools}
    assert all(schema["type"] == "object" for schema in by_name.values())
    assert all(schema["additionalProperties"] is False for schema in by_name.values())

    smoke = by_name[RUN_AGENT_SMOKE_TOOL]
    assert smoke["required"] == ["query"]
    assert set(smoke["properties"]) == {"query", "thread_id", "correlation_id"}
    assert smoke["properties"]["query"]["minLength"] == 1
    assert smoke["properties"]["query"]["maxLength"] == 512

    submit = by_name[RUN_AGENT_SUBMIT_TOOL]
    assert submit["required"] == ["query"]
    assert set(submit["properties"]) == {"query", "thread_id", "correlation_id", "options"}

    status = by_name[RUN_AGENT_STATUS_TOOL]
    assert status["required"] == ["run_id"]
    assert set(status["properties"]) == {"run_id"}

    ingest = by_name[RAG_INGEST_TOOL]
    assert set(ingest["properties"]) == {"text", "source_url", "thread_id", "correlation_id", "metadata"}
    assert "required" not in ingest or not ingest["required"]

    search = by_name[RAG_SEARCH_TOOL]
    assert search["required"] == ["query"]
    assert set(search["properties"]) == {"query", "limit", "score_threshold", "correlation_id"}
    assert search["properties"]["query"]["maxLength"] == 8192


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
    assert result.structured_content["research_queries"] == ["example domain"]
    assert result.structured_content["planner_status"] == "model"
    assert result.structured_content["selected_urls"] == ["https://example.com/"]
    assert result.structured_content["source_documents"][0]["adapter"] == "scrape"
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


@pytest.mark.anyio
async def test_rag_ingest_text_happy_path_forwards_metadata_and_ids():
    harness = HarnessStub()
    result = await call_tool(
        harness,
        {
            "text": "alpha document",
            "thread_id": VALID_THREAD_ID,
            "correlation_id": VALID_CORRELATION_ID,
            "metadata": {"topic": "test"},
        },
        tool_name=RAG_INGEST_TOOL,
    )
    assert result.is_error is False
    assert result.structured_content["status"] == "ok"
    assert result.structured_content["content_hash"] == "a" * 64
    call = harness.rag_calls[0]
    assert call["path"] == "/v1/rag/ingest"
    assert call["correlation_id"] == VALID_CORRELATION_ID
    assert call["payload"] == {
        "correlation_id": VALID_CORRELATION_ID,
        "text": "alpha document",
        "thread_id": VALID_THREAD_ID,
        "metadata": {"topic": "test"},
    }


@pytest.mark.anyio
async def test_rag_ingest_url_happy_path_forwards_url():
    harness = HarnessStub()
    result = await call_tool(
        harness,
        {"source_url": "https://example.com/page", "correlation_id": VALID_CORRELATION_ID},
        tool_name=RAG_INGEST_TOOL,
    )
    assert result.is_error is False
    assert harness.rag_calls[0]["payload"]["source_url"] == "https://example.com/page"
    assert "text" not in harness.rag_calls[0]["payload"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"correlation_id": VALID_CORRELATION_ID},
        {"text": "alpha", "source_url": "https://example.com", "correlation_id": VALID_CORRELATION_ID},
    ],
)
async def test_rag_ingest_requires_exactly_one_source_before_upstream(arguments):
    harness = HarnessStub()
    result = await call_tool(harness, arguments, tool_name=RAG_INGEST_TOOL)
    assert result.is_error is True
    assert "exactly one" in result.content[0].text
    assert harness.rag_calls == []


@pytest.mark.anyio
async def test_rag_search_forwards_limit_threshold_and_correlation():
    harness = HarnessStub()
    result = await call_tool(
        harness,
        {"query": "alpha", "limit": 3, "score_threshold": 0.5, "correlation_id": VALID_CORRELATION_ID},
        tool_name=RAG_SEARCH_TOOL,
    )
    assert result.is_error is False
    assert result.structured_content["hits"][0]["score"] == 0.91
    call = harness.rag_calls[0]
    assert call["path"] == "/v1/rag/query"
    assert call["payload"] == {
        "query": "alpha",
        "limit": 3,
        "correlation_id": VALID_CORRELATION_ID,
        "score_threshold": 0.5,
    }


@pytest.mark.anyio
async def test_rag_search_omitted_correlation_is_generated_before_upstream():
    harness = HarnessStub()
    result = await call_tool(harness, {"query": "alpha"}, tool_name=RAG_SEARCH_TOOL)
    assert result.is_error is False
    call = harness.rag_calls[0]
    generated = call["correlation_id"]
    uuid.UUID(generated)
    assert call["payload"]["correlation_id"] == generated
    assert call["payload"]["limit"] == 5
    assert "score_threshold" not in call["payload"]


@pytest.mark.anyio
async def test_rag_extra_arguments_are_protocol_errors_and_never_reach_upstream():
    harness = HarnessStub()
    server = build_mcp_server(harness)
    async with Client(server, mode="legacy") as client:
        with pytest.raises(MCPError) as exc_info:
            await client.call_tool(
                RAG_SEARCH_TOOL,
                {"query": "q", "correlation_id": VALID_CORRELATION_ID, "extra": True},
            )
    assert exc_info.value.code == -32602
    assert harness.rag_calls == []


@pytest.mark.anyio
async def test_rag_upstream_errors_and_malformed_results_are_sanitized():
    timeout = HarnessStub(rag_exception=HarnessClientTimeout("raw timeout http://internal-upstream"))
    result = await call_tool(timeout, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RAG_SEARCH_TOOL)
    assert result.is_error is True
    assert "harness RAG operation timed out" in result.content[0].text
    assert "internal-upstream" not in result.content[0].text

    malformed = HarnessStub(rag_response=ResponseStub(status_code=200, malformed_json=True))
    result = await call_tool(malformed, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RAG_SEARCH_TOOL)
    assert result.is_error is True
    assert "harness returned malformed RAG operation result" in result.content[0].text


@pytest.mark.anyio
async def test_rag_mismatched_upstream_correlation_is_rejected():
    bad_payload = {
        "status": "ok",
        "collection": "default_collection",
        "correlation_id": "mismatch-12345678",
        "hits": [],
    }
    harness = HarnessStub(rag_response=ResponseStub(status_code=200, payload=bad_payload))
    result = await call_tool(harness, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RAG_SEARCH_TOOL)
    assert result.is_error is True
    assert "harness returned mismatched correlation ID" in result.content[0].text


@pytest.mark.anyio
async def test_run_agent_submit_happy_path_forwards_ids_and_options():
    harness = HarnessStub()
    result = await call_tool(
        harness,
        {
            "query": "example domain",
            "thread_id": VALID_THREAD_ID,
            "correlation_id": VALID_CORRELATION_ID,
            "options": {"max_loops": 2, "max_steps": 16, "wall_clock_timeout_ms": 60000},
        },
        tool_name=RUN_AGENT_SUBMIT_TOOL,
    )
    assert result.is_error is False
    assert result.structured_content["status"] == "running"
    assert result.structured_content["run_id"] == VALID_RUN_ID
    assert result.structured_content["correlation_id"] == VALID_CORRELATION_ID
    call = harness.rag_calls[0]
    assert call["path"] == "/v1/agent/runs"
    assert call["correlation_id"] == VALID_CORRELATION_ID
    assert call["payload"] == {
        "query": "example domain",
        "correlation_id": VALID_CORRELATION_ID,
        "thread_id": VALID_THREAD_ID,
        "options": {"max_loops": 2, "max_steps": 16, "wall_clock_timeout_ms": 60000},
    }


@pytest.mark.anyio
async def test_run_agent_submit_omitted_ids_generate_correlation_and_omit_optional_fields():
    harness = HarnessStub()
    result = await call_tool(harness, {"query": "example domain"}, tool_name=RUN_AGENT_SUBMIT_TOOL)
    assert result.is_error is False
    call = harness.rag_calls[0]
    generated = call["correlation_id"]
    uuid.UUID(generated)
    assert call["payload"]["correlation_id"] == generated
    assert "thread_id" not in call["payload"]
    assert "options" not in call["payload"]
    assert result.structured_content["correlation_id"] == generated


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"query": "", "correlation_id": VALID_CORRELATION_ID},
        {"query": "x" * 513, "correlation_id": VALID_CORRELATION_ID},
        {"query": "q", "options": {"max_loops": 5}, "correlation_id": VALID_CORRELATION_ID},
        {"query": "q", "options": {"max_steps": 2}, "correlation_id": VALID_CORRELATION_ID},
        {"query": "q", "options": {"wall_clock_timeout_ms": 100}, "correlation_id": VALID_CORRELATION_ID},
    ],
)
async def test_run_agent_submit_invalid_inputs_are_rejected_before_upstream(arguments):
    harness = HarnessStub()
    result = await call_tool(harness, arguments, tool_name=RUN_AGENT_SUBMIT_TOOL)
    assert result.is_error is True
    assert harness.rag_calls == []


@pytest.mark.anyio
async def test_run_agent_submit_extra_arguments_are_protocol_errors():
    harness = HarnessStub()
    server = build_mcp_server(harness)
    async with Client(server, mode="legacy") as client:
        with pytest.raises(MCPError) as exc_info:
            await client.call_tool(
                RUN_AGENT_SUBMIT_TOOL,
                {"query": "q", "correlation_id": VALID_CORRELATION_ID, "extra": True},
            )
    assert exc_info.value.code == -32602
    assert harness.rag_calls == []


@pytest.mark.anyio
async def test_run_agent_submit_upstream_errors_are_sanitized():
    timeout = HarnessStub(rag_exception=HarnessClientTimeout("raw timeout http://internal-upstream"))
    result = await call_tool(timeout, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RUN_AGENT_SUBMIT_TOOL)
    assert result.is_error is True
    assert "harness run operation timed out" in result.content[0].text
    assert "internal-upstream" not in result.content[0].text

    failing = HarnessStub(rag_exception=HarnessClientError("raw transport http://internal-upstream"))
    result = await call_tool(failing, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RUN_AGENT_SUBMIT_TOOL)
    assert result.is_error is True
    assert "harness run operation unavailable" in result.content[0].text
    assert "internal-upstream" not in result.content[0].text

    wrong_status = HarnessStub(rag_response=ResponseStub(status_code=200, payload={"detail": "raw backend detail"}))
    result = await call_tool(wrong_status, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RUN_AGENT_SUBMIT_TOOL)
    assert result.is_error is True
    assert "harness run operation failed" in result.content[0].text
    assert "raw backend detail" not in result.content[0].text

    malformed = HarnessStub(rag_response=ResponseStub(status_code=202, malformed_json=True))
    result = await call_tool(malformed, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RUN_AGENT_SUBMIT_TOOL)
    assert result.is_error is True
    assert "harness returned malformed run operation result" in result.content[0].text


@pytest.mark.anyio
async def test_run_agent_submit_mismatched_correlation_is_rejected():
    bad_payload = {"status": "running", "run_id": VALID_RUN_ID, "correlation_id": "mismatch-12345678", "thread_id": VALID_THREAD_ID}
    harness = HarnessStub(rag_response=ResponseStub(status_code=202, payload=bad_payload))
    result = await call_tool(harness, {"query": "q", "correlation_id": VALID_CORRELATION_ID}, tool_name=RUN_AGENT_SUBMIT_TOOL)
    assert result.is_error is True
    assert "harness returned mismatched correlation ID" in result.content[0].text


@pytest.mark.anyio
async def test_run_agent_status_happy_path_returns_full_status():
    harness = HarnessStub()
    result = await call_tool(harness, {"run_id": VALID_RUN_ID}, tool_name=RUN_AGENT_STATUS_TOOL)
    assert result.is_error is False
    assert result.structured_content["status"] == "ok"
    assert result.structured_content["run_id"] == VALID_RUN_ID
    assert result.structured_content["result"]["loop_count"] == 1
    assert result.structured_content["result"]["evaluations"][0]["outcome"] == "exit_sufficient"
    assert result.structured_content["step_trace"][0]["node"] == "success_node"
    call = harness.get_calls[0]
    assert call["path"] == f"/v1/agent/runs/{VALID_RUN_ID}"
    uuid.UUID(call["correlation_id"])


@pytest.mark.anyio
@pytest.mark.parametrize(
    "run_id",
    [
        "not-a-run-id",
        "../healthz",
        "123e4567-e89b-42d3-a456-42661417400z",
        "123e4567",
    ],
)
async def test_run_agent_status_invalid_run_id_is_rejected_before_upstream(run_id):
    harness = HarnessStub()
    result = await call_tool(harness, {"run_id": run_id}, tool_name=RUN_AGENT_STATUS_TOOL)
    assert result.is_error is True
    assert harness.get_calls == []


@pytest.mark.anyio
async def test_run_agent_status_extra_arguments_are_protocol_errors():
    harness = HarnessStub()
    server = build_mcp_server(harness)
    async with Client(server, mode="legacy") as client:
        with pytest.raises(MCPError) as exc_info:
            await client.call_tool(
                RUN_AGENT_STATUS_TOOL,
                {"run_id": VALID_RUN_ID, "correlation_id": VALID_CORRELATION_ID},
            )
    assert exc_info.value.code == -32602
    assert harness.get_calls == []


@pytest.mark.anyio
async def test_run_agent_status_upstream_errors_are_sanitized():
    timeout = HarnessStub(get_exception=HarnessClientTimeout("raw timeout http://internal-upstream"))
    result = await call_tool(timeout, {"run_id": VALID_RUN_ID}, tool_name=RUN_AGENT_STATUS_TOOL)
    assert result.is_error is True
    assert "harness run operation timed out" in result.content[0].text
    assert "internal-upstream" not in result.content[0].text

    failing = HarnessStub(get_exception=HarnessClientError("raw transport http://internal-upstream"))
    result = await call_tool(failing, {"run_id": VALID_RUN_ID}, tool_name=RUN_AGENT_STATUS_TOOL)
    assert result.is_error is True
    assert "harness run operation unavailable" in result.content[0].text

    not_found = HarnessStub(get_response=ResponseStub(status_code=404, payload={"detail": "run not found raw"}))
    result = await call_tool(not_found, {"run_id": VALID_RUN_ID}, tool_name=RUN_AGENT_STATUS_TOOL)
    assert result.is_error is True
    assert "harness run operation failed" in result.content[0].text
    assert "run not found raw" not in result.content[0].text

    malformed = HarnessStub(get_response=ResponseStub(status_code=200, malformed_json=True))
    result = await call_tool(malformed, {"run_id": VALID_RUN_ID}, tool_name=RUN_AGENT_STATUS_TOOL)
    assert result.is_error is True
    assert "harness returned malformed run operation result" in result.content[0].text


@pytest.mark.anyio
async def test_run_agent_status_mismatched_run_id_is_rejected():
    harness = HarnessStub(get_response=ResponseStub(status_code=200, payload={
        "status": "ok",
        "run_id": "00000000-0000-0000-0000-000000000000",
        "correlation_id": VALID_CORRELATION_ID,
        "thread_id": VALID_THREAD_ID,
        "step_trace": [],
        "result": None,
        "error": None,
    }))
    result = await call_tool(harness, {"run_id": VALID_RUN_ID}, tool_name=RUN_AGENT_STATUS_TOOL)
    assert result.is_error is True
    assert "harness returned mismatched run ID" in result.content[0].text
