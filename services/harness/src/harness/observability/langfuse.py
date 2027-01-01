"""Best-effort Langfuse observability emitter.

Uses the public ingestion API directly over the existing httpx dependency instead
of the Langfuse SDK so the harness keeps its hash-pinned minimal dependency set.
Emission is fire-and-forget: observability failures are contained, counted, and
never block or fail an agent run. Disabled entirely when unconfigured.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import uuid
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 20000
MAX_BATCH_EVENTS = 20


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truncate(value: object, limit: int = MAX_TEXT_CHARS) -> object:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"…[truncated {len(value) - limit} chars]"
    return value


class LangfuseEmitter:
    """Fire-and-forget batch emitter for the Langfuse public ingestion API."""

    def __init__(self, *, base_url: str, public_key: str, secret_key: str, timeout_ms: int, client: httpx.AsyncClient | None = None):
        self._base_url = base_url.rstrip("/")
        token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}
        self._timeout = timeout_ms / 1000
        self._client = client
        self.dropped_events = 0
        self.emitted_events = 0

    @property
    def enabled(self) -> bool:
        return bool(self._base_url)

    def _schedule(self, events: list[dict]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.dropped_events += len(events)
            return
        task = loop.create_task(self._post(events))
        task.add_done_callback(self._swallow)

    def _swallow(self, task: asyncio.Task) -> None:
        try:
            task.result()
        except Exception:
            pass

    async def _post(self, events: list[dict]) -> None:
        try:
            if self._client is not None:
                response = await self._client.post(f"{self._base_url}/api/public/ingestion", json={"batch": events}, headers=self._headers, timeout=self._timeout)
            else:
                async with httpx.AsyncClient() as client:
                    response = await client.post(f"{self._base_url}/api/public/ingestion", json={"batch": events}, headers=self._headers, timeout=self._timeout)
            if response.status_code in {200, 201, 207}:
                self.emitted_events += len(events)
            else:
                self.dropped_events += len(events)
                logger.warning("langfuse ingestion returned status %s", response.status_code)
        except Exception as exc:  # noqa: BLE001 - observability must never fail a run
            self.dropped_events += len(events)
            logger.warning("langfuse ingestion failed: %s", exc)

    def emit_trace(self, *, trace_id: str, name: str, input_text: str | None = None, output_text: str | None = None, metadata: dict | None = None) -> None:
        body: dict = {"id": trace_id, "name": name}
        if input_text is not None:
            body["input"] = _truncate(input_text)
        if output_text is not None:
            body["output"] = _truncate(output_text)
        if metadata:
            body["metadata"] = metadata
        self._schedule([{
            "id": str(uuid.uuid4()),
            "type": "trace-create",
            "timestamp": _utc_now_iso(),
            "body": body,
        }])

    def emit_generation(
        self,
        *,
        trace_id: str,
        name: str,
        model: str,
        input_messages: object,
        output_text: str,
        start_time: datetime,
        end_time: datetime,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        metadata: dict | None = None,
    ) -> None:
        body: dict = {
            "id": str(uuid.uuid4()),
            "traceId": trace_id,
            "name": name,
            "model": model,
            "startTime": start_time.isoformat(),
            "endTime": end_time.isoformat(),
        }
        if isinstance(input_messages, list):
            body["input"] = [
                {"role": str(message.get("role")), "content": _truncate(str(message.get("content") or ""))}
                for message in input_messages
                if isinstance(message, dict)
            ]
        elif input_messages is not None:
            body["input"] = _truncate(str(input_messages))
        if output_text:
            body["output"] = _truncate(output_text)
        usage: dict = {}
        if prompt_tokens is not None:
            usage["input"] = prompt_tokens
        if completion_tokens is not None:
            usage["output"] = completion_tokens
        if usage:
            body["usage"] = usage
        if metadata:
            body["metadata"] = metadata
        self._schedule([{
            "id": str(uuid.uuid4()),
            "type": "generation-create",
            "timestamp": _utc_now_iso(),
            "body": body,
        }])


class NullEmitter:
    """No-op emitter used when Langfuse is unconfigured."""

    dropped_events = 0
    emitted_events = 0

    @property
    def enabled(self) -> bool:
        return False

    def emit_trace(self, **kwargs) -> None:
        return None

    def emit_generation(self, **kwargs) -> None:
        return None


def build_emitter(settings) -> LangfuseEmitter | NullEmitter:
    if not settings.langfuse_base_url:
        return NullEmitter()
    return LangfuseEmitter(
        base_url=settings.langfuse_base_url,
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        timeout_ms=settings.langfuse_emit_timeout_ms,
    )
