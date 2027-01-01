import asyncio
from datetime import datetime, timezone

import httpx

from harness.observability.langfuse import LangfuseEmitter, NullEmitter


class RecordingTransport(httpx.AsyncBaseTransport):
    def __init__(self, status=207, fail=False):
        self.status = status
        self.fail = fail
        self.requests = []

    async def handle_async_request(self, request):
        self.requests.append(request)
        if self.fail:
            raise httpx.ConnectError("langfuse unreachable")
        return httpx.Response(self.status, json={"status": "ok"})


def make_emitter(transport):
    client = httpx.AsyncClient(transport=transport)
    return LangfuseEmitter(base_url="http://langfuse-web:3000", public_key="pk-lf-test", secret_key="sk-lf-test", timeout_ms=1000, client=client)


def drain():
    asyncio.get_event_loop()
    import time
    time.sleep(0.15)


def test_disabled_null_emitter_is_noop():
    emitter = NullEmitter()
    assert emitter.enabled is False
    emitter.emit_trace(trace_id="t", name="x")
    emitter.emit_generation(trace_id="t", name="g", model="m", input_messages=[], output_text="", start_time=datetime.now(timezone.utc), end_time=datetime.now(timezone.utc))


def test_trace_event_shape_and_auth():
    transport = RecordingTransport()
    emitter = make_emitter(transport)

    async def run():
        emitter.emit_trace(trace_id="corr-1", name="agent-run", input_text="q", metadata={"run_id": "r1"})
        await asyncio.sleep(0.2)

    asyncio.run(run())
    assert len(transport.requests) == 1
    request = transport.requests[0]
    import base64
    assert request.headers["authorization"] == "Basic " + base64.b64encode(b"pk-lf-test:sk-lf-test").decode()
    import json
    body = json.loads(request.content)
    event = body["batch"][0]
    assert event["type"] == "trace-create"
    assert event["body"]["id"] == "corr-1"
    assert event["body"]["name"] == "agent-run"
    assert event["body"]["input"] == "q"
    assert event["body"]["metadata"]["run_id"] == "r1"
    assert emitter.emitted_events == 1
    assert emitter.dropped_events == 0


def test_generation_event_shape_with_usage():
    transport = RecordingTransport()
    emitter = make_emitter(transport)
    start = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 31, 12, 0, 5, tzinfo=timezone.utc)

    async def run():
        emitter.emit_generation(
            trace_id="corr-2",
            name="ollama-router",
            model="test-model",
            input_messages=[{"role": "user", "content": "hello"}],
            output_text="world",
            start_time=start,
            end_time=end,
            prompt_tokens=10,
            completion_tokens=5,
        )
        await asyncio.sleep(0.2)

    asyncio.run(run())
    import json
    body = json.loads(transport.requests[0].content)
    event = body["batch"][0]
    assert event["type"] == "generation-create"
    gen = event["body"]
    assert gen["traceId"] == "corr-2"
    assert gen["model"] == "test-model"
    assert gen["input"] == [{"role": "user", "content": "hello"}]
    assert gen["output"] == "world"
    assert gen["usage"] == {"input": 10, "output": 5}
    assert gen["startTime"] == start.isoformat()
    assert gen["endTime"] == end.isoformat()


def test_transport_failure_is_contained_and_counted():
    transport = RecordingTransport(fail=True)
    emitter = make_emitter(transport)

    async def run():
        emitter.emit_trace(trace_id="corr-3", name="agent-run")
        await asyncio.sleep(0.2)

    asyncio.run(run())
    assert emitter.dropped_events == 1
    assert emitter.emitted_events == 0


def test_long_text_is_truncated():
    transport = RecordingTransport()
    emitter = make_emitter(transport)

    async def run():
        emitter.emit_trace(trace_id="corr-4", name="agent-run", input_text="x" * 25000)
        await asyncio.sleep(0.2)

    asyncio.run(run())
    import json
    body = json.loads(transport.requests[0].content)
    text = body["batch"][0]["body"]["input"]
    assert len(text) < 25000
    assert "truncated" in text
