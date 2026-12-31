"""API-level coverage for the asynchronous run submit/poll endpoints.

The registry itself is stubbed here so the HTTP contract surface (validation,
correlation-ID enforcement, response shape) is verified without PostgreSQL;
registry durability and recovery are covered by live verification.
"""

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from harness.main import create_app
from test_api_smoke import make_settings, memory_checkpointer_factory  # noqa: F401


class StubRunRegistry:
    def __init__(self):
        self.submitted = []
        self.rows = {}

    async def submit(self, payload):
        run_id = "0192a5f0-0000-7000-8000-000000000001"
        thread_id = payload.thread_id or "thread-stub-0001"
        self.submitted.append(payload)
        self.rows[run_id] = {
            "run_id": run_id,
            "status": "running",
            "correlation_id": payload.correlation_id,
            "thread_id": thread_id,
            "created_at": "2026-01-01T00:00:00Z",
            "started_at": "2026-01-01T00:00:01Z",
            "finished_at": None,
            "progress": {"step_trace": [{"node": "plan_node", "status": "completed", "detail": "planned 1 research queries; planner=model"}], "loop_count": 0},
            "result": None,
            "error": None,
        }
        return run_id, thread_id

    async def load_run(self, run_id):
        return self.rows.get(run_id)


@pytest.fixture
def runs_client():
    with TestClient(create_app(make_settings(), checkpointer_factory=memory_checkpointer_factory)) as test_client:
        registry = StubRunRegistry()
        test_client.app.state.run_registry = registry
        yield test_client


def submit_body(**overrides):
    body = {"query": "compare ports", "correlation_id": "runs-api-00001"}
    body.update(overrides)
    return body


def test_submit_returns_202_with_run_and_thread_ids(runs_client):
    response = runs_client.post("/v1/agent/runs", headers={"X-Correlation-ID": "runs-api-00001"}, json=submit_body())
    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "running"
    assert payload["run_id"] == "0192a5f0-0000-7000-8000-000000000001"
    assert payload["thread_id"] == "thread-stub-0001"
    assert payload["correlation_id"] == "runs-api-00001"


def test_submit_accepts_bounded_options(runs_client):
    response = runs_client.post(
        "/v1/agent/runs",
        headers={"X-Correlation-ID": "runs-api-00001"},
        json=submit_body(options={"max_loops": 3, "max_steps": 30, "wall_clock_timeout_ms": 900000}),
    )
    assert response.status_code == 202
    registry = runs_client.app.state.run_registry
    assert registry.submitted[0].options.max_loops == 3
    assert registry.submitted[0].options.max_steps == 30


@pytest.mark.parametrize(
    "options",
    [
        {"max_loops": 5},
        {"max_loops": -1},
        {"max_steps": 3},
        {"max_steps": 65},
        {"wall_clock_timeout_ms": 9999},
        {"wall_clock_timeout_ms": 3600001},
    ],
)
def test_submit_rejects_out_of_bounds_options(runs_client, options):
    response = runs_client.post("/v1/agent/runs", headers={"X-Correlation-ID": "runs-api-00001"}, json=submit_body(options=options))
    assert response.status_code == 422


def test_submit_rejects_extra_fields(runs_client):
    response = runs_client.post("/v1/agent/runs", headers={"X-Correlation-ID": "runs-api-00001"}, json=submit_body(unexpected="nope"))
    assert response.status_code == 422


def test_submit_rejects_mismatched_correlation_header(runs_client):
    response = runs_client.post("/v1/agent/runs", headers={"X-Correlation-ID": "runs-api-other"}, json=submit_body())
    assert response.status_code == 400


def test_status_returns_running_progress_with_step_trace(runs_client):
    submit = runs_client.post("/v1/agent/runs", headers={"X-Correlation-ID": "runs-api-00001"}, json=submit_body())
    run_id = submit.json()["run_id"]
    response = runs_client.get(f"/v1/agent/runs/{run_id}", headers={"X-Correlation-ID": "runs-api-00002"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "running"
    assert payload["result"] is None
    assert payload["step_trace"][0]["node"] == "plan_node"
    assert payload["created_at"] == "2026-01-01T00:00:00Z"
    assert payload["finished_at"] is None


def test_status_returns_embedded_result_when_finished(runs_client):
    submit = runs_client.post("/v1/agent/runs", headers={"X-Correlation-ID": "runs-api-00001"}, json=submit_body())
    run_id = submit.json()["run_id"]
    registry = runs_client.app.state.run_registry
    registry.rows[run_id]["status"] = "ok"
    registry.rows[run_id]["finished_at"] = "2026-01-01T00:02:00Z"
    registry.rows[run_id]["result"] = {
        "status": "ok",
        "query": "compare ports",
        "correlation_id": "runs-api-00001",
        "thread_id": "thread-stub-0001",
        "research_queries": ["compare ports"],
        "planner_status": "model",
        "selected_url": None,
        "selected_urls": [],
        "source_documents": [],
        "source_adapter": None,
        "rag_hits": [],
        "rag_status": "empty",
        "rag_hit_count": 0,
        "synthesis": "done",
        "errors": [],
        "step_trace": [{"node": "success_node", "status": "completed", "detail": "terminal success"}],
        "loop_count": 1,
        "evaluations": [{"loop": 0, "sufficient": False, "missing": "thin", "followup_queries": ["retry"], "outcome": "loop"}],
        "steps_used": 9,
        "search_result_count": 2,
        "extracted_content_chars": 100,
        "extracted_content_preview": "x" * 100,
    }
    response = runs_client.get(f"/v1/agent/runs/{run_id}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["result"]["synthesis"] == "done"
    assert payload["result"]["loop_count"] == 1
    assert payload["result"]["evaluations"][0]["outcome"] == "loop"
    assert payload["step_trace"][0]["node"] == "success_node"
    assert payload["finished_at"] == "2026-01-01T00:02:00Z"


def test_status_unknown_run_returns_404(runs_client):
    response = runs_client.get("/v1/agent/runs/0192a5f0-9999-7000-8000-000000000099")
    assert response.status_code == 404


def test_status_rejects_unsafe_run_id(runs_client):
    response = runs_client.get("/v1/agent/runs/not-a-uuid")
    assert response.status_code == 422


def test_pure_option_resolution_bounds():
    from types import SimpleNamespace

    from harness.runs import effective_run_options

    settings = make_settings()
    resolved = effective_run_options(settings, None)
    assert resolved == {"max_loops": 0, "max_steps": 24, "wall_clock_timeout_ms": 600000}
    resolved = effective_run_options(settings, SimpleNamespace(max_loops=4, max_steps=64, wall_clock_timeout_ms=3600000))
    assert resolved == {"max_loops": 4, "max_steps": 40, "wall_clock_timeout_ms": 1800000}
    resolved = effective_run_options(settings, SimpleNamespace(max_loops=1, max_steps=None, wall_clock_timeout_ms=None))
    assert resolved == {"max_loops": 1, "max_steps": 24, "wall_clock_timeout_ms": 600000}
