import asyncio
import re
import uuid
from datetime import datetime, timezone
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from harness.adapters.base import AdapterError
from harness.adapters.inference import InferenceAdapter
from harness.contracts.v1.inference import EmbeddingRequest, EmbeddingResponse, InferenceRequest, InferenceResponse, ModelRole
from harness.logging import current_correlation_id

_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
_RETRYABLE_STATUSES = {408, 429}


class OllamaInferenceError(AdapterError):
    """The Ollama inference adapter failed or returned an invalid response."""


class OllamaInferenceAdapter(InferenceAdapter):
    def __init__(
        self,
        *,
        base_url: str,
        role_models: Mapping[ModelRole, str],
        embedding_num_threads: int,
        timeout: httpx.Timeout,
        max_retries: int,
        retry_backoff_ms: int,
        correlation_id_header: str,
        keep_alive: str,
        client: httpx.AsyncClient | None = None,
        emitter=None,
    ) -> None:
        self._validate_base_url(base_url)
        expected_roles = {ModelRole.ROUTER, ModelRole.SYNTHESIZER, ModelRole.EMBEDDINGS}
        if set(role_models) != expected_roles:
            raise ValueError("role_models must contain exactly router, synthesizer, and embeddings")
        if any(not model or not model.strip() for model in role_models.values()):
            raise ValueError("role model names must be non-empty")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if retry_backoff_ms < 0:
            raise ValueError("retry_backoff_ms must be non-negative")
        if not 1 <= embedding_num_threads <= 128:
            raise ValueError("embedding_num_threads must be between 1 and 128")
        if not keep_alive or len(keep_alive) > 16 or not re.fullmatch(r"-1|0|[0-9]+(?:ns|us|ms|s|m|h)?", keep_alive):
            raise ValueError("keep_alive must be an Ollama duration such as '5m', '24h', '0', or '-1'")

        self.role_models = dict(role_models)
        self.embedding_num_threads = embedding_num_threads
        self.max_retries = max_retries
        self.retry_backoff_ms = retry_backoff_ms
        self.correlation_id_header = correlation_id_header
        self.keep_alive = keep_alive
        self._client = client or httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self._owns_client = client is None
        self._emitter = emitter

    @staticmethod
    def _validate_base_url(base_url: str) -> None:
        try:
            parts = urlsplit(base_url)
            parts.port
        except ValueError as exc:
            raise ValueError("inference base URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("inference base URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("inference base URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("inference base URL must not contain a query string or fragment")

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _effective_correlation_id(self, supplied: str | None) -> str:
        correlation_id = supplied or current_correlation_id()
        if correlation_id == "-":
            correlation_id = str(uuid.uuid4())
        if not _SAFE_CORRELATION_ID.fullmatch(correlation_id):
            raise OllamaInferenceError("correlation ID is not safe for outbound HTTP headers")
        return correlation_id

    async def _retry_delay(self, failed_attempt: int) -> None:
        delay_ms = self.retry_backoff_ms * (2**failed_attempt)
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000)

    async def _post_json(self, path: str, payload: dict[str, Any], correlation_id: str) -> dict[str, Any]:
        headers = {self.correlation_id_header: correlation_id}
        for attempt in range(self.max_retries + 1):
            try:
                response = await self._client.post(path, json=payload, headers=headers)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise OllamaInferenceError(f"ollama transport error after {attempt + 1} attempt(s)") from exc
                await self._retry_delay(attempt)
                continue

            if response.status_code < 400:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise OllamaInferenceError("ollama returned malformed JSON") from exc
                if not isinstance(data, dict):
                    raise OllamaInferenceError("ollama returned a non-object JSON response")
                return data

            retryable = response.status_code in _RETRYABLE_STATUSES or response.status_code >= 500
            if retryable and attempt < self.max_retries:
                await self._retry_delay(attempt)
                continue
            raise OllamaInferenceError(f"ollama returned HTTP {response.status_code}")

        raise OllamaInferenceError("ollama retry loop exited unexpectedly")

    @staticmethod
    def _required_string(data: dict[str, Any], field: str) -> str:
        value = data.get(field)
        if not isinstance(value, str) or not value:
            raise OllamaInferenceError(f"ollama response is missing string field {field!r}")
        return value

    @staticmethod
    def _required_nonnegative_int(data: dict[str, Any], field: str) -> int:
        value = data.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise OllamaInferenceError(f"ollama response is missing non-negative integer field {field!r}")
        return value

    @staticmethod
    def _optional_load_duration_ms(data: dict[str, Any]) -> int | None:
        value = data.get("load_duration")
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return None
        return value // 1_000_000

    async def generate(self, request: InferenceRequest) -> InferenceResponse:
        correlation_id = self._effective_correlation_id(request.correlation_id)
        configured_model = self.role_models[request.role]
        started_at = datetime.now(timezone.utc)
        payload = {
            "model": configured_model,
            "messages": [{"role": message.role, "content": message.content} for message in request.messages],
            "stream": False,
            "think": False,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        data = await self._post_json("/api/chat", payload, correlation_id)
        message = data.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise OllamaInferenceError("ollama chat response is missing message.content")

        try:
            response = InferenceResponse(
                role=request.role,
                model=self._required_string(data, "model"),
                content=message["content"],
                prompt_tokens=self._required_nonnegative_int(data, "prompt_eval_count"),
                completion_tokens=self._required_nonnegative_int(data, "eval_count"),
                load_duration_ms=self._optional_load_duration_ms(data),
                correlation_id=correlation_id,
            )
        except ValidationError as exc:
            raise OllamaInferenceError("ollama chat response failed contract validation") from exc
        if self._emitter is not None and self._emitter.enabled:
            self._emitter.emit_generation(
                trace_id=correlation_id,
                name=f"ollama-{request.role.value}",
                model=response.model,
                input_messages=[{"role": message.role, "content": message.content} for message in request.messages],
                output_text=response.content,
                start_time=started_at,
                end_time=datetime.now(timezone.utc),
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                metadata={"temperature": request.temperature, "max_tokens": request.max_tokens},
            )
        return response

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        correlation_id = self._effective_correlation_id(request.correlation_id)
        started_at = datetime.now(timezone.utc)
        payload = {
            "model": self.role_models[ModelRole.EMBEDDINGS],
            "input": request.inputs,
            "keep_alive": self.keep_alive,
            "options": {"num_thread": self.embedding_num_threads},
        }
        data = await self._post_json("/api/embed", payload, correlation_id)
        embeddings = data.get("embeddings")
        if not isinstance(embeddings, list):
            raise OllamaInferenceError("ollama embedding response is missing embeddings")

        try:
            response = EmbeddingResponse(
                model=self._required_string(data, "model"),
                embeddings=embeddings,
                load_duration_ms=self._optional_load_duration_ms(data),
                correlation_id=correlation_id,
            )
        except ValidationError as exc:
            raise OllamaInferenceError("ollama embedding response failed contract validation") from exc
        if self._emitter is not None and self._emitter.enabled:
            self._emitter.emit_generation(
                trace_id=correlation_id,
                name="ollama-embeddings",
                model=response.model,
                input_messages=f"{len(request.inputs)} input(s): " + "; ".join(str(item)[:200] for item in request.inputs[:3]),
                output_text=f"{len(response.embeddings)} embedding vector(s) of dimension {len(response.embeddings[0]) if response.embeddings else 0}",
                start_time=started_at,
                end_time=datetime.now(timezone.utc),
                metadata={"input_count": len(request.inputs)},
            )
        return response
