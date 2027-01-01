import logging
import re
import time
import uuid
from dataclasses import replace
from typing import Annotated, Any, Mapping

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS
from pydantic import Field, ValidationError

from mcp_server.contracts import RagIngestResult, RagSearchResult, SmokeRunOptions, SmokeRunResult, SmokeRunStatusResult, SmokeRunSubmitResult
from mcp_server.harness_client import HarnessClient, HarnessClientError, HarnessClientTimeout
from mcp_server.logging import correlation_id_context

logger = logging.getLogger(__name__)
RUN_AGENT_SMOKE_TOOL = "run_agent_smoke"
RUN_AGENT_SUBMIT_TOOL = "run_agent_submit"
RUN_AGENT_STATUS_TOOL = "run_agent_status"
RAG_INGEST_TOOL = "rag_ingest"
RAG_SEARCH_TOOL = "rag_search"
_ALLOWED_TOOL_ARGUMENTS = {
    RUN_AGENT_SMOKE_TOOL: {"query", "thread_id", "correlation_id", "collection"},
    RUN_AGENT_SUBMIT_TOOL: {"query", "thread_id", "correlation_id", "options", "collection"},
    RUN_AGENT_STATUS_TOOL: {"run_id"},
    RAG_INGEST_TOOL: {"text", "source_url", "thread_id", "correlation_id", "metadata", "collection"},
    RAG_SEARCH_TOOL: {"query", "limit", "score_threshold", "correlation_id", "collection"},
}
_SAFE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$"
_SAFE_ID_RE = re.compile(_SAFE_ID_PATTERN)


def publish_http_correlation_id(ctx, correlation_id: str) -> None:
    """Expose the canonical MCP correlation ID to the outer ASGI access logger.

    Streamable HTTP passes the Starlette request through message metadata. The
    scope dictionary is shared with the host application even when the JSON-RPC
    handler runs in a child task whose contextvar changes cannot propagate back
    to the outer middleware.
    """

    request = getattr(ctx, "request", None)
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict):
        scope["mcp_server.correlation_id"] = correlation_id


SafeOptionalId = Annotated[
    str | None,
    Field(
        default=None,
        min_length=8,
        max_length=128,
        pattern=_SAFE_ID_PATTERN,
        description="Optional safe identifier containing letters, digits, underscore, dot, colon, or hyphen.",
    ),
]


async def strict_arguments_correlation_and_tool_logging(ctx, call_next):
    """Validate raw tool arguments and provide protocol-level structured logging.

    MCP SDK function argument models inherit pydantic's default extra-ignore
    behavior. This middleware runs before parameter validation, so it can reject
    unknown keys instead of allowing the SDK to discard them silently.
    """

    started = time.perf_counter()
    generated_correlation_id = str(uuid.uuid4())
    correlation_id_context.set(generated_correlation_id)
    publish_http_correlation_id(ctx, generated_correlation_id)
    tool_name = None
    rewritten_ctx = ctx
    outcome = "success"

    try:
        if ctx.method == "tools/call" and isinstance(ctx.params, Mapping):
            raw_tool_name = ctx.params.get("name")
            tool_name = raw_tool_name if isinstance(raw_tool_name, str) else None
            arguments = ctx.params.get("arguments")
            allowed_arguments = _ALLOWED_TOOL_ARGUMENTS.get(tool_name or "")
            if allowed_arguments is not None and isinstance(arguments, Mapping):
                extra_fields = sorted(str(key) for key in arguments if key not in allowed_arguments)
                if extra_fields:
                    raise MCPError(
                        code=INVALID_PARAMS,
                        message="Extra tool arguments are not permitted",
                        data={"fields": extra_fields},
                    )
                supplied_correlation_id = arguments.get("correlation_id")
                if supplied_correlation_id is None and "correlation_id" in allowed_arguments:
                    rewritten_arguments = dict(arguments)
                    rewritten_arguments["correlation_id"] = generated_correlation_id
                    rewritten_params = dict(ctx.params)
                    rewritten_params["arguments"] = rewritten_arguments
                    rewritten_ctx = replace(ctx, params=rewritten_params)
                elif isinstance(supplied_correlation_id, str) and _SAFE_ID_RE.fullmatch(supplied_correlation_id):
                    correlation_id_context.set(supplied_correlation_id)
                    publish_http_correlation_id(ctx, supplied_correlation_id)

        return await call_next(rewritten_ctx)
    except Exception:
        outcome = "error"
        raise
    finally:
        latency_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "mcp request completed",
            extra={
                "structured_fields": {
                    "mcp_method": ctx.method,
                    "tool_name": tool_name,
                    "outcome": outcome,
                    "latency_ms": round(latency_ms, 3),
                }
            },
        )


async def execute_rag_operation(harness_client: HarnessClient, path: str, payload: dict[str, Any], correlation_id: str, response_model):
    try:
        upstream = await harness_client.post_json(path, payload, correlation_id=correlation_id)
    except HarnessClientTimeout as exc:
        raise ToolError("harness RAG operation timed out") from exc
    except HarnessClientError as exc:
        raise ToolError("harness RAG operation unavailable") from exc

    if upstream.status_code != 200:
        raise ToolError("harness RAG operation failed")
    try:
        data: Any = upstream.json()
        result = response_model.model_validate(data)
    except (ValueError, ValidationError) as exc:
        raise ToolError("harness returned malformed RAG operation result") from exc
    if result.correlation_id != correlation_id:
        raise ToolError("harness returned mismatched correlation ID")
    return result


def build_mcp_server(harness_client: HarnessClient) -> MCPServer:
    server = MCPServer(
        "selfhosted-agent-stack",
        version="0.1.0",
        instructions=(
            "Use run_agent_smoke for deterministic end-to-end smoke execution against the "
            "self-hosted search, extraction, rendering, synthesis, and checkpointing chain. "
            "Use rag_ingest and rag_search for deterministic content-addressed RAG ingestion "
            "and retrieval."
        ),
        middleware=[strict_arguments_correlation_and_tool_logging],
    )

    @server.tool(name=RUN_AGENT_SMOKE_TOOL)
    async def run_agent_smoke(
        query: Annotated[
            str,
            Field(min_length=1, max_length=512, description="Search query or question for the deterministic smoke graph."),
        ],
        thread_id: SafeOptionalId = None,
        correlation_id: SafeOptionalId = None,
        collection: Annotated[
            str | None,
            Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$", description="Retrieval collection for the run; defaults to the server-configured collection."),
        ] = None,
    ) -> SmokeRunResult:
        """Execute the deterministic checkpointed agent smoke graph."""
        effective_correlation_id = correlation_id or str(uuid.uuid4())
        upstream_payload: dict[str, str] = {"query": query, "correlation_id": effective_correlation_id}
        if thread_id is not None:
            upstream_payload["thread_id"] = thread_id
        if collection is not None:
            upstream_payload["collection"] = collection

        try:
            upstream = await harness_client.run_smoke(upstream_payload, correlation_id=effective_correlation_id)
        except HarnessClientTimeout as exc:
            raise ToolError("harness execution timed out") from exc
        except HarnessClientError as exc:
            raise ToolError("harness execution unavailable") from exc

        if upstream.status_code != 200:
            raise ToolError("harness execution failed")
        try:
            data: Any = upstream.json()
            result = SmokeRunResult.model_validate(data)
        except (ValueError, ValidationError) as exc:
            raise ToolError("harness returned malformed execution result") from exc
        if result.correlation_id != effective_correlation_id:
            raise ToolError("harness returned mismatched correlation ID")
        return result

    @server.tool(name=RUN_AGENT_SUBMIT_TOOL)
    async def run_agent_submit(
        query: Annotated[
            str,
            Field(min_length=1, max_length=512, description="Search query or question for the asynchronous agent run."),
        ],
        thread_id: SafeOptionalId = None,
        correlation_id: SafeOptionalId = None,
        options: Annotated[
            SmokeRunOptions | None,
            Field(default=None, description="Optional execution bounds: max_loops, max_steps, wall_clock_timeout_ms."),
        ] = None,
        collection: Annotated[
            str | None,
            Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$", description="Retrieval collection for the run; defaults to the server-configured collection."),
        ] = None,
    ) -> SmokeRunSubmitResult:
        """Submit an asynchronous agent run and return its run identifier."""
        effective_correlation_id = correlation_id or str(uuid.uuid4())
        upstream_payload: dict[str, Any] = {"query": query, "correlation_id": effective_correlation_id}
        if thread_id is not None:
            upstream_payload["thread_id"] = thread_id
        if collection is not None:
            upstream_payload["collection"] = collection
        if options is not None:
            upstream_payload["options"] = options.model_dump(mode="json", exclude_none=True)

        try:
            upstream = await harness_client.post_json("/v1/agent/runs", upstream_payload, correlation_id=effective_correlation_id)
        except HarnessClientTimeout as exc:
            raise ToolError("harness run operation timed out") from exc
        except HarnessClientError as exc:
            raise ToolError("harness run operation unavailable") from exc

        if upstream.status_code != 202:
            raise ToolError("harness run operation failed")
        try:
            data: Any = upstream.json()
            result = SmokeRunSubmitResult.model_validate(data)
        except (ValueError, ValidationError) as exc:
            raise ToolError("harness returned malformed run operation result") from exc
        if result.correlation_id != effective_correlation_id:
            raise ToolError("harness returned mismatched correlation ID")
        return result

    @server.tool(name=RUN_AGENT_STATUS_TOOL)
    async def run_agent_status(
        run_id: Annotated[
            str,
            Field(
                min_length=32,
                max_length=36,
                pattern=r"^[0-9a-fA-F-]{32,36}$",
                description="Hexadecimal run identifier with dashes returned by run_agent_submit.",
            ),
        ],
    ) -> SmokeRunStatusResult:
        """Fetch the status and result of an asynchronous agent run."""
        effective_correlation_id = str(uuid.uuid4())
        try:
            upstream = await harness_client.get_json(f"/v1/agent/runs/{run_id}", correlation_id=effective_correlation_id)
        except HarnessClientTimeout as exc:
            raise ToolError("harness run operation timed out") from exc
        except HarnessClientError as exc:
            raise ToolError("harness run operation unavailable") from exc

        if upstream.status_code != 200:
            raise ToolError("harness run operation failed")
        try:
            data: Any = upstream.json()
            result = SmokeRunStatusResult.model_validate(data)
        except (ValueError, ValidationError) as exc:
            raise ToolError("harness returned malformed run operation result") from exc
        if result.run_id != run_id:
            raise ToolError("harness returned mismatched run ID")
        return result

    @server.tool(name=RAG_INGEST_TOOL)
    async def rag_ingest(
        text: Annotated[
            str | None,
            Field(default=None, min_length=1, max_length=200000, description="Document text to ingest."),
        ] = None,
        source_url: Annotated[
            str | None,
            Field(default=None, min_length=12, max_length=2048, pattern=r"^https?://", description="HTTP or HTTPS URL to extract and ingest."),
        ] = None,
        thread_id: SafeOptionalId = None,
        correlation_id: SafeOptionalId = None,
        metadata: Annotated[
            dict[str, str] | None,
            Field(default=None, max_length=16, description="Optional bounded user metadata; reserved provenance keys are rejected upstream."),
        ] = None,
        collection: Annotated[
            str | None,
            Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$", description="Target collection; defaults to the server-configured collection."),
        ] = None,
    ) -> RagIngestResult:
        """Ingest text or one URL into the deterministic RAG collection."""
        if (text is None) == (source_url is None):
            raise ToolError("exactly one of text or source_url is required")
        effective_correlation_id = correlation_id or str(uuid.uuid4())
        upstream_payload: dict[str, Any] = {"correlation_id": effective_correlation_id}
        if text is not None:
            upstream_payload["text"] = text
        if source_url is not None:
            upstream_payload["source_url"] = source_url
        if thread_id is not None:
            upstream_payload["thread_id"] = thread_id
        if metadata is not None:
            upstream_payload["metadata"] = metadata
        if collection is not None:
            upstream_payload["collection"] = collection
        return await execute_rag_operation(harness_client, "/v1/rag/ingest", upstream_payload, effective_correlation_id, RagIngestResult)

    @server.tool(name=RAG_SEARCH_TOOL)
    async def rag_search(
        query: Annotated[
            str,
            Field(min_length=1, max_length=8192, description="Natural-language query for vector retrieval."),
        ],
        limit: Annotated[int, Field(default=5, ge=1, le=50, description="Maximum number of hits to return.")] = 5,
        score_threshold: Annotated[
            float | None,
            Field(default=None, ge=0, le=1, description="Optional minimum vector similarity score."),
        ] = None,
        collection: Annotated[
            str | None,
            Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$", description="Target collection; defaults to the server-configured collection."),
        ] = None,
        correlation_id: SafeOptionalId = None,
    ) -> RagSearchResult:
        """Search the deterministic RAG collection and return scored chunks."""
        effective_correlation_id = correlation_id or str(uuid.uuid4())
        upstream_payload: dict[str, Any] = {
            "query": query,
            "limit": limit,
            "correlation_id": effective_correlation_id,
        }
        if score_threshold is not None:
            upstream_payload["score_threshold"] = score_threshold
        if collection is not None:
            upstream_payload["collection"] = collection
        return await execute_rag_operation(harness_client, "/v1/rag/query", upstream_payload, effective_correlation_id, RagSearchResult)

    # The SDK generates input schemas before our protocol middleware runs.
    # Advertise the same closed object shape that the middleware enforces.
    for tool_name in _ALLOWED_TOOL_ARGUMENTS:
        tool = server._tool_manager.get_tool(tool_name)  # noqa: SLF001 - pinned SDK extension point
        if tool is not None:
            tool.parameters["additionalProperties"] = False
    return server
