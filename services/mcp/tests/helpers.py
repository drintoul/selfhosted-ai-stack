from mcp_server.config import Settings

VALID_API_KEY = "0123456789abcdef0123456789abcdef"
VALID_CORRELATION_ID = "corr-12345678"
VALID_THREAD_ID = "thread-12345678"


def settings_kwargs(**overrides):
    values = {
        "mcp_host": "127.0.0.1",
        "mcp_container_port": 8000,
        "mcp_log_level": "INFO",
        "mcp_api_key": VALID_API_KEY,
        "mcp_harness_base_url": "http://agent-harness:8000",
        "mcp_harness_correlation_id_header": "X-Correlation-ID",
        "mcp_allowed_hosts": "mcp:8000,agent-mcp:8000,127.0.0.1:8000,localhost:8000,testserver",
        "mcp_allowed_origins": "",
        "mcp_max_request_bytes": 65536,
        "mcp_rate_limit_requests": 30,
        "mcp_rate_limit_window_seconds": 60,
        "mcp_harness_connect_timeout_ms": 2000,
        "mcp_harness_read_timeout_ms": 180000,
        "mcp_harness_write_timeout_ms": 10000,
        "mcp_harness_pool_timeout_ms": 2000,
        "mcp_ready_timeout_ms": 2000,
        "mcp_session_idle_timeout_seconds": 1800,
        "mcp_max_sessions": 1000,
    }
    values.update(overrides)
    return values


def make_settings(**overrides) -> Settings:
    return Settings(**settings_kwargs(**overrides))


def smoke_payload(*, query: str, correlation_id: str, thread_id: str = VALID_THREAD_ID) -> dict:
    return {
        "status": "ok",
        "query": query,
        "correlation_id": correlation_id,
        "thread_id": thread_id,
        "selected_url": "https://example.com",
        "source_adapter": "scrape",
        "synthesis": "deterministic synthesis",
        "errors": [],
        "step_trace": [
            {"node": "search_node", "status": "completed", "detail": "selected result"},
            {"node": "success_node", "status": "completed", "detail": "terminal success"},
        ],
        "steps_used": 2,
        "search_result_count": 1,
        "extracted_content_chars": 100,
        "extracted_content_preview": "extracted preview",
    }


class ResponseStub:
    def __init__(self, *, status_code: int = 200, payload: dict | None = None, malformed_json: bool = False) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {"status": "ok"}
        self._malformed_json = malformed_json

    def json(self):
        if self._malformed_json:
            raise ValueError("invalid JSON")
        return self._payload


class HarnessStub:
    def __init__(
        self,
        *,
        response: ResponseStub | None = None,
        smoke_exception: Exception | None = None,
        health_response: ResponseStub | None = None,
        health_exception: Exception | None = None,
        mismatch_correlation: bool = False,
    ) -> None:
        self.response = response
        self.smoke_exception = smoke_exception
        self.health_response = health_response or ResponseStub(payload={"status": "ok"})
        self.health_exception = health_exception
        self.mismatch_correlation = mismatch_correlation
        self.smoke_calls: list[dict] = []
        self.health_calls = 0
        self.closed = False

    async def run_smoke(self, payload: dict[str, str], *, correlation_id: str):
        self.smoke_calls.append({"payload": dict(payload), "correlation_id": correlation_id})
        if self.smoke_exception is not None:
            raise self.smoke_exception
        if self.response is not None:
            return self.response
        response_correlation_id = "mismatch-12345678" if self.mismatch_correlation else correlation_id
        return ResponseStub(
            payload=smoke_payload(
                query=payload["query"],
                correlation_id=response_correlation_id,
                thread_id=payload.get("thread_id", VALID_THREAD_ID),
            )
        )

    async def health(self):
        self.health_calls += 1
        if self.health_exception is not None:
            raise self.health_exception
        return self.health_response

    async def aclose(self) -> None:
        self.closed = True
