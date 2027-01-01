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
        "research_queries": [query],
        "planner_status": "model",
        "selected_url": "https://example.com",
        "selected_urls": ["https://example.com"],
        "source_documents": [
            {
                "index": 1,
                "url": "https://example.com",
                "title": "Example",
                "research_query": query,
                "adapter": "scrape",
                "chars": 100,
            }
        ],
        "source_adapter": "scrape",
        "synthesis": "deterministic synthesis",
        "errors": [],
        "step_trace": [
            {"node": "search_node", "status": "completed", "detail": "selected result"},
            {"node": "success_node", "status": "completed", "detail": "terminal success"},
        ],
        "loop_count": 1,
        "evaluations": [
            {"loop": 0, "sufficient": True, "missing": "", "followup_queries": [], "outcome": "exit_sufficient"}
        ],
        "steps_used": 4,
        "search_result_count": 1,
        "extracted_content_chars": 100,
        "extracted_content_preview": "extracted preview",
    }


VALID_RUN_ID = "123e4567-e89b-42d3-a456-426614174000"


def run_submit_payload(*, correlation_id: str, thread_id: str = VALID_THREAD_ID) -> dict:
    return {"status": "running", "run_id": VALID_RUN_ID, "correlation_id": correlation_id, "thread_id": thread_id}


def run_status_payload(*, run_id: str, correlation_id: str, query: str = "example domain") -> dict:
    return {
        "status": "ok",
        "run_id": run_id,
        "correlation_id": correlation_id,
        "thread_id": VALID_THREAD_ID,
        "created_at": "2026-12-28T00:00:00.000Z",
        "started_at": "2026-12-28T00:00:01.000Z",
        "finished_at": "2026-12-28T00:00:05.000Z",
        "step_trace": [{"node": "success_node", "status": "completed", "detail": "terminal success"}],
        "result": smoke_payload(query=query, correlation_id=correlation_id),
        "error": None,
    }


def rag_ingest_payload(*, correlation_id: str, source_url=None) -> dict:
    return {
        "status": "ok",
        "collection": "default_collection",
        "correlation_id": correlation_id,
        "thread_id": VALID_THREAD_ID,
        "source_type": "url" if source_url else "text",
        "source_url": source_url,
        "source_adapter": "scrape" if source_url else "none",
        "content_hash": "a" * 64,
        "input_chunk_count": 1,
        "upserted_count": 1,
        "deduplicated_count": 0,
        "overwritten_count": 0,
        "point_ids": ["123e4567-e89b-42d3-a456-426614174000"],
        "ingested_at": "2026-12-28T00:00:00.000Z",
    }


def rag_search_payload(*, correlation_id: str) -> dict:
    return {
        "status": "ok",
        "collection": "default_collection",
        "correlation_id": correlation_id,
        "hits": [
            {
                "id": "123e4567-e89b-42d3-a456-426614174000",
                "score": 0.91,
                "text": "matched chunk",
                "metadata": {"content_hash": "a" * 64, "source_url": "https://example.com"},
            }
        ],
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
        rag_exception: Exception | None = None,
        rag_response: ResponseStub | None = None,
        get_exception: Exception | None = None,
        get_response: ResponseStub | None = None,
    ) -> None:
        self.response = response
        self.smoke_exception = smoke_exception
        self.health_response = health_response or ResponseStub(payload={"status": "ok"})
        self.health_exception = health_exception
        self.mismatch_correlation = mismatch_correlation
        self.rag_exception = rag_exception
        self.rag_response = rag_response
        self.get_exception = get_exception
        self.get_response = get_response
        self.smoke_calls: list[dict] = []
        self.rag_calls: list[dict] = []
        self.get_calls: list[dict] = []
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

    async def post_json(self, path: str, payload: dict, *, correlation_id: str):
        self.rag_calls.append({"path": path, "payload": dict(payload), "correlation_id": correlation_id})
        if self.rag_exception is not None:
            raise self.rag_exception
        if self.rag_response is not None:
            return self.rag_response
        if path == "/v1/rag/ingest":
            return ResponseStub(payload=rag_ingest_payload(correlation_id=correlation_id, source_url=payload.get("source_url")))
        if path == "/v1/rag/query":
            return ResponseStub(payload=rag_search_payload(correlation_id=correlation_id))
        if path == "/v1/agent/runs":
            return ResponseStub(status_code=202, payload=run_submit_payload(correlation_id=correlation_id, thread_id=payload.get("thread_id", VALID_THREAD_ID)))
        return ResponseStub(status_code=404, payload={"detail": "unknown path"})

    async def get_json(self, path: str, *, correlation_id: str):
        self.get_calls.append({"path": path, "correlation_id": correlation_id})
        if self.get_exception is not None:
            raise self.get_exception
        if self.get_response is not None:
            return self.get_response
        if path.startswith("/v1/agent/runs/"):
            run_id = path.rsplit("/", 1)[-1]
            return ResponseStub(payload=run_status_payload(run_id=run_id, correlation_id=correlation_id))
        return ResponseStub(status_code=404, payload={"detail": "unknown path"})

    async def health(self):
        self.health_calls += 1
        if self.health_exception is not None:
            raise self.health_exception
        return self.health_response

    async def aclose(self) -> None:
        self.closed = True
