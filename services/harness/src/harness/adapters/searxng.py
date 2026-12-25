import asyncio
import re
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from harness.adapters.base import AdapterError
from harness.adapters.search import SearchAdapter
from harness.contracts.v1.search import SearchRequest, SearchResponse, SearchResult
from harness.logging import current_correlation_id
from harness.policy.egress import EgressPolicyError, validate_egress_url

_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
_RETRYABLE_STATUSES = {408, 429}


class SearxngSearchError(AdapterError):
    """The SearXNG search adapter failed or returned an invalid response."""


class SearxngSearchAdapter(SearchAdapter):
    def __init__(
        self,
        *,
        base_url: str,
        timeout: httpx.Timeout,
        max_retries: int,
        retry_backoff_ms: int,
        correlation_id_header: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._validate_base_url(base_url)
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if retry_backoff_ms < 0:
            raise ValueError("retry_backoff_ms must be non-negative")

        self.max_retries = max_retries
        self.retry_backoff_ms = retry_backoff_ms
        self.correlation_id_header = correlation_id_header
        self._client = client or httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self._owns_client = client is None

    @staticmethod
    def _validate_base_url(base_url: str) -> None:
        try:
            parts = urlsplit(base_url)
            parts.port
        except ValueError as exc:
            raise ValueError("search base URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("search base URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("search base URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("search base URL must not contain a query string or fragment")

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _effective_correlation_id(self, supplied: str | None) -> str:
        correlation_id = supplied or current_correlation_id()
        if correlation_id == "-":
            correlation_id = str(uuid.uuid4())
        if not _SAFE_CORRELATION_ID.fullmatch(correlation_id):
            raise SearxngSearchError("correlation ID is not safe for outbound HTTP headers")
        return correlation_id

    async def _retry_delay(self, failed_attempt: int) -> None:
        delay_ms = self.retry_backoff_ms * (2**failed_attempt)
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000)

    async def _get_json(self, params: dict[str, str], correlation_id: str) -> dict[str, Any]:
        headers = {self.correlation_id_header: correlation_id}
        for attempt in range(self.max_retries + 1):
            try:
                response = await self._client.get("/search", params=params, headers=headers)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise SearxngSearchError(f"searxng transport error after {attempt + 1} attempt(s)") from exc
                await self._retry_delay(attempt)
                continue

            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise SearxngSearchError("searxng returned malformed JSON") from exc
                if not isinstance(data, dict):
                    raise SearxngSearchError("searxng returned a non-object JSON response")
                return data

            retryable = response.status_code in _RETRYABLE_STATUSES or response.status_code >= 500
            if retryable and attempt < self.max_retries:
                await self._retry_delay(attempt)
                continue
            raise SearxngSearchError(f"searxng returned HTTP {response.status_code}")

        raise SearxngSearchError("searxng retry loop exited unexpectedly")

    @staticmethod
    def _engine_from_result(item: dict[str, Any]) -> str | None:
        engine = item.get("engine")
        if isinstance(engine, str) and engine.strip():
            return engine
        engines = item.get("engines")
        if isinstance(engines, list) and engines:
            first = engines[0]
            if isinstance(first, str) and first.strip():
                return first
        return None

    @staticmethod
    def _normalized_results(data: dict[str, Any], max_results: int) -> list[SearchResult]:
        raw_results = data.get("results")
        if not isinstance(raw_results, list):
            raise SearxngSearchError("searxng response is missing results list")

        normalized: list[SearchResult] = []
        for position, item in enumerate(raw_results, start=1):
            if len(normalized) >= max_results:
                break
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            title = item.get("title")
            snippet = item.get("content", "")
            engine = SearxngSearchAdapter._engine_from_result(item)
            if not isinstance(url, str) or not isinstance(title, str) or not isinstance(snippet, str) or engine is None:
                continue
            try:
                validate_egress_url(url)
                normalized.append(
                    SearchResult(
                        title=title,
                        url=url,
                        snippet=snippet,
                        engine=engine,
                        position=position,
                    )
                )
            except (EgressPolicyError, ValidationError):
                continue
        return normalized

    async def search(self, request: SearchRequest) -> SearchResponse:
        correlation_id = self._effective_correlation_id(request.correlation_id)
        params = {
            "q": request.query,
            "format": "json",
            "safesearch": "1" if request.safe_search else "0",
            "pageno": "1",
        }
        started = time.monotonic()
        data = await self._get_json(params, correlation_id)
        took_ms = int((time.monotonic() - started) * 1000)
        try:
            return SearchResponse(
                provider="searxng",
                results=self._normalized_results(data, request.max_results),
                took_ms=took_ms,
                correlation_id=correlation_id,
            )
        except ValidationError as exc:
            raise SearxngSearchError("searxng response failed contract validation") from exc
