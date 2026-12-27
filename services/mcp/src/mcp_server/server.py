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

from mcp_server.contracts import SmokeRunResult
from mcp_server.harness_client import HarnessClient, HarnessClientError, HarnessClientTimeout
from mcp_server.logging import correlation_id_context

logger = logging.getLogger(__name__)
RUN_AGENT_SMOKE_TOOL = "run_agent_smoke"
_ALLOWED_RUN_ARGUMENTS = {"query", "thread_id", "correlation_id"}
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
            if tool_name == RUN_AGENT_SMOKE_TOOL and isinstance(arguments, Mapping):
                extra_fields = sorted(str(key) for key in arguments if key not in _ALLOWED_RUN_ARGUMENTS)
                if extra_fields:
                    raise MCPError(
                        code=INVALID_PARAMS,
                        message="Extra tool arguments are not permitted",
                        data={"fields": extra_fields},
                    )
                supplied_correlation_id = arguments.get("correlation_id")
                if supplied_correlation_id is None:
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


def build_mcp_server(harness_client: HarnessClient) -> MCPServer:
    server = MCPServer(
        "selfhosted-agent-stack",
        version="0.1.0",
        instructions=(
            "Use run_agent_smoke for deterministic end-to-end smoke execution against the "
            "self-hosted search, extraction, rendering, synthesis, and checkpointing chain."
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
    ) -> SmokeRunResult:
        """Execute the deterministic checkpointed agent smoke graph."""
        effective_correlation_id = correlation_id or str(uuid.uuid4())
        upstream_payload: dict[str, str] = {"query": query, "correlation_id": effective_correlation_id}
        if thread_id is not None:
            upstream_payload["thread_id"] = thread_id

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

    # The SDK generates the input schema before our protocol middleware runs.
    # Advertise the same closed object shape that the middleware enforces.
    tool = server._tool_manager.get_tool(RUN_AGENT_SMOKE_TOOL)  # noqa: SLF001 - pinned SDK extension point
    if tool is not None:
        tool.parameters["additionalProperties"] = False
    return server
