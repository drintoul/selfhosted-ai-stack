import asyncio
import re
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from harness.adapters.base import AdapterError
from harness.adapters.scraper import ScraperAdapter
from harness.contracts.v1.scraper import CrawlRequest, CrawlResponse, JavaScriptEscalation, ScrapeRequest, ScrapeResponse
from harness.logging import current_correlation_id
from harness.policy.egress import EgressPolicyError, validate_egress_url

_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
_RETRYABLE_STATUSES = {408, 429}
_JS_WARNING = "builds its content with JavaScript"


class FirecrawlScrapeError(AdapterError):
    """The Firecrawl extraction adapter failed or returned an invalid response."""


class FirecrawlScraperAdapter(ScraperAdapter):
    def __init__(self, *, base_url: str, token: str, timeout: httpx.Timeout, max_retries: int, retry_backoff_ms: int,
                 crawl_poll_interval_ms: int, correlation_id_header: str, client: httpx.AsyncClient | None = None) -> None:
        self._validate_base_url(base_url)
        if not token:
            raise ValueError("firecrawl token must be non-empty")
        self.max_retries = max_retries
        self.retry_backoff_ms = retry_backoff_ms
        self.crawl_poll_interval_ms = crawl_poll_interval_ms
        self.correlation_id_header = correlation_id_header
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = client or httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self._owns_client = client is None

    @staticmethod
    def _validate_base_url(base_url: str) -> None:
        try:
            parts = urlsplit(base_url); parts.port
        except ValueError as exc:
            raise ValueError("firecrawl base URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("firecrawl base URL must be a clean absolute http or https URL")

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _correlation_id(self, supplied: str | None) -> str:
        correlation_id = supplied or current_correlation_id()
        if correlation_id == "-":
            correlation_id = str(uuid.uuid4())
        if not _SAFE_CORRELATION_ID.fullmatch(correlation_id):
            raise FirecrawlScrapeError("correlation ID is not safe for outbound HTTP headers")
        return correlation_id

    async def _delay(self, attempt: int) -> None:
        delay = self.retry_backoff_ms * (2**attempt)
        if delay:
            await asyncio.sleep(delay / 1000)

    async def _json_request(self, method: str, path: str, correlation_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {**self._headers, self.correlation_id_header: correlation_id}
        for attempt in range(self.max_retries + 1):
            try:
                response = await self._client.request(method, path, json=payload, headers=headers)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    raise FirecrawlScrapeError("firecrawl transport error") from exc
                await self._delay(attempt); continue
            if response.status_code == 200:
                try: data = response.json()
                except ValueError as exc: raise FirecrawlScrapeError("firecrawl returned malformed JSON") from exc
                if not isinstance(data, dict): raise FirecrawlScrapeError("firecrawl returned non-object JSON")
                return data
            retryable = response.status_code in _RETRYABLE_STATUSES or response.status_code >= 500
            if retryable and attempt < self.max_retries:
                await self._delay(attempt); continue
            raise FirecrawlScrapeError(f"firecrawl returned HTTP {response.status_code}")
        raise FirecrawlScrapeError("firecrawl retry loop exited unexpectedly")

    @staticmethod
    def _validate_url(url: str) -> None:
        try: validate_egress_url(url)
        except EgressPolicyError as exc: raise FirecrawlScrapeError(f"URL denied by egress policy: {exc}") from exc

    @classmethod
    def _validated_http_url(cls, value: Any) -> str | None:
        if not isinstance(value, str): return None
        try: validate_egress_url(value); return value
        except EgressPolicyError: return None

    @staticmethod
    def _metadata(raw: Any) -> dict[str, str]:
        if not isinstance(raw, dict): return {}
        return {str(k): str(v) for k, v in list(raw.items())[:128] if isinstance(v, (str, int, float, bool))}

    @classmethod
    def _page(cls, doc: dict[str, Any], correlation_id: str) -> ScrapeResponse:
        metadata_raw = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
        final_url = metadata_raw.get("url") or metadata_raw.get("sourceURL") or doc.get("url")
        if not isinstance(final_url, str) or cls._validated_http_url(final_url) is None:
            raise FirecrawlScrapeError("firecrawl returned a denied or missing final URL")
        status = metadata_raw.get("statusCode")
        if not isinstance(status, int) or not 100 <= status <= 599:
            raise FirecrawlScrapeError("firecrawl returned missing or invalid page status")
        links = [u for u in (cls._validated_http_url(item) for item in doc.get("links", []) if isinstance(item, str)) if u]
        metadata = cls._metadata(metadata_raw)
        warning = doc.get("warning") if isinstance(doc.get("warning"), str) else metadata.get("warning", "")
        title = doc.get("title") if isinstance(doc.get("title"), str) else metadata.get("title")
        requires_js = _JS_WARNING in warning
        try:
            return ScrapeResponse(
                url=final_url, status_code=status, title=title,
                markdown=doc.get("markdown") if isinstance(doc.get("markdown"), str) else None,
                html=doc.get("html") if isinstance(doc.get("html"), str) else None,
                links=links[:1000], metadata=metadata, requires_js=requires_js,
                javascript_escalation=JavaScriptEscalation(reason="javascript_rendering_required", recommended_action="playwright_render", confidence="medium") if requires_js else None,
                correlation_id=correlation_id,
            )
        except ValidationError as exc: raise FirecrawlScrapeError("firecrawl page failed contract validation") from exc

    @staticmethod
    def _formats(formats: list[str]) -> list[str]:
        return [{"raw_html": "rawHtml"}.get(item, item) for item in formats]

    async def scrape(self, request: ScrapeRequest) -> ScrapeResponse:
        url = str(request.url); self._validate_url(url)
        correlation_id = self._correlation_id(request.correlation_id)
        payload = {"url": url, "formats": self._formats(list(request.formats)), "timeout": request.timeout_ms, "onlyMainContent": True}
        envelope = await self._json_request("POST", "/v2/scrape", correlation_id, payload)
        if envelope.get("success") is not True or not isinstance(envelope.get("data"), dict):
            raise FirecrawlScrapeError("firecrawl scrape response was unsuccessful or malformed")
        return self._page(envelope["data"], correlation_id)

    async def crawl(self, request: CrawlRequest) -> CrawlResponse:
        url = str(request.start_url); self._validate_url(url)
        correlation_id = self._correlation_id(request.correlation_id)
        payload = {"url": url, "limit": request.max_pages, "scrapeOptions": {"formats": self._formats(list(request.formats)), "timeout": min(request.timeout_ms, 30000)}}
        started = time.monotonic(); deadline = started + request.timeout_ms / 1000
        submitted = await self._json_request("POST", "/v2/crawl", correlation_id, payload)
        job_id = submitted.get("id")
        if submitted.get("success") is not True or not isinstance(job_id, str) or not job_id:
            raise FirecrawlScrapeError("firecrawl crawl submission was unsuccessful or malformed")
        status = "scraping"; data: list[Any] = []
        while time.monotonic() < deadline:
            poll = await self._json_request("GET", f"/v2/crawl/{job_id}", correlation_id)
            status = poll.get("status") if isinstance(poll.get("status"), str) else "failed"
            data = poll.get("data") if isinstance(poll.get("data"), list) else []
            if status in {"completed", "failed", "cancelled"}: break
            await asyncio.sleep(self.crawl_poll_interval_ms / 1000)
        else: status = "failed"
        if status != "completed":
            raise FirecrawlScrapeError(f"firecrawl crawl did not complete: {status}")
        pages = [self._page(item, correlation_id) for item in data[: request.max_pages] if isinstance(item, dict)]
        try:
            return CrawlResponse(start_url=url, pages=pages, completed=True, requires_js=any(p.requires_js for p in pages), correlation_id=correlation_id)
        except ValidationError as exc: raise FirecrawlScrapeError("firecrawl crawl failed contract validation") from exc
