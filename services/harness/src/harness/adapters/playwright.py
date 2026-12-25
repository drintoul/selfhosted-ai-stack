import asyncio
import re
import uuid
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from harness.adapters.base import AdapterError
from harness.adapters.browser import BrowserAdapter
from harness.contracts.v1.browser import BrowserRenderRequest, BrowserRenderResponse
from harness.logging import current_correlation_id
from harness.policy.egress import EgressPolicyError, validate_egress_url

_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
_RETRYABLE_STATUSES = {408, 429}


class PlaywrightBrowserError(AdapterError):
    """The Playwright rendering adapter failed or returned an invalid response."""


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(); self.title_parts=[]; self.text_parts=[]; self._skip=0; self._in_title=False
    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}: self._skip += 1
        if tag == "title": self._in_title=True
    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self._skip: self._skip -= 1
        if tag == "title": self._in_title=False
    def handle_data(self, data):
        text=" ".join(data.split())
        if not text: return
        if self._in_title: self.title_parts.append(text)
        elif not self._skip: self.text_parts.append(text)


def extract_html_text(html: str) -> tuple[str | None, str]:
    parser=_TextExtractor()
    try: parser.feed(html)
    except Exception: pass
    title=" ".join(parser.title_parts).strip() or None
    return title, " ".join(parser.text_parts).strip()


class PlaywrightBrowserAdapter(BrowserAdapter):
    def __init__(self, *, base_url: str, timeout: httpx.Timeout, max_retries: int, retry_backoff_ms: int,
                 correlation_id_header: str, client: httpx.AsyncClient | None = None) -> None:
        self._validate_base_url(base_url); self.max_retries=max_retries; self.retry_backoff_ms=retry_backoff_ms
        self.correlation_id_header=correlation_id_header; self._client=client or httpx.AsyncClient(base_url=base_url,timeout=timeout); self._owns_client=client is None
    @staticmethod
    def _validate_base_url(base_url: str) -> None:
        try: parts=urlsplit(base_url); parts.port
        except ValueError as exc: raise ValueError("playwright base URL syntax is invalid") from exc
        if parts.scheme not in {"http","https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment: raise ValueError("playwright base URL must be a clean absolute http or https URL")
    async def aclose(self) -> None:
        if self._owns_client: await self._client.aclose()
    def _correlation_id(self,supplied:str|None)->str:
        cid=supplied or current_correlation_id()
        if cid=="-": cid=str(uuid.uuid4())
        if not _SAFE_CORRELATION_ID.fullmatch(cid): raise PlaywrightBrowserError("correlation ID is not safe for outbound HTTP headers")
        return cid
    async def _delay(self,attempt:int)->None:
        delay=self.retry_backoff_ms*(2**attempt)
        if delay: await asyncio.sleep(delay/1000)
    async def _post_json(self,payload:dict[str,Any],cid:str)->dict[str,Any]:
        headers={self.correlation_id_header:cid}
        for attempt in range(self.max_retries+1):
            try: response=await self._client.post("/scrape",json=payload,headers=headers)
            except httpx.TransportError as exc:
                if attempt>=self.max_retries: raise PlaywrightBrowserError("playwright transport error") from exc
                await self._delay(attempt); continue
            if response.status_code==200:
                try: data=response.json()
                except ValueError as exc: raise PlaywrightBrowserError("playwright returned malformed JSON") from exc
                if not isinstance(data,dict): raise PlaywrightBrowserError("playwright returned non-object JSON")
                return data
            retryable=response.status_code in _RETRYABLE_STATUSES or response.status_code>=500
            if retryable and attempt<self.max_retries: await self._delay(attempt); continue
            raise PlaywrightBrowserError(f"playwright returned HTTP {response.status_code}")
        raise PlaywrightBrowserError("playwright retry loop exited unexpectedly")
    @staticmethod
    def _validate_url(url:str)->None:
        try: validate_egress_url(url)
        except EgressPolicyError as exc: raise PlaywrightBrowserError(f"URL denied by egress policy: {exc}") from exc
    async def render(self,request:BrowserRenderRequest)->BrowserRenderResponse:
        url=str(request.url); self._validate_url(url); cid=self._correlation_id(request.correlation_id)
        payload={"url":url,"wait_after_load":request.wait_after_load_ms,"timeout":request.timeout_ms}
        if request.check_selector: payload["check_selector"]=request.check_selector
        data=await self._post_json(payload,cid)
        final_url=data.get("url")
        if not isinstance(final_url,str): raise PlaywrightBrowserError("playwright returned missing final URL")
        self._validate_url(final_url)
        html=data.get("content"); status=data.get("pageStatusCode")
        if not isinstance(html,str) or not isinstance(status,int) or not 100<=status<=599: raise PlaywrightBrowserError("playwright returned invalid content or status")
        title,text=extract_html_text(html)
        metadata={k:str(data[k]) for k in ["contentType","etag","pageError"] if isinstance(data.get(k),str)}
        try: return BrowserRenderResponse(url=final_url,status_code=status,title=title,html=html,text=text,metadata=metadata,correlation_id=cid)
        except ValidationError as exc: raise PlaywrightBrowserError("playwright response failed contract validation") from exc
