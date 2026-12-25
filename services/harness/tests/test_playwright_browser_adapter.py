import asyncio
import json

import httpx
import pytest

from harness.adapters.playwright import PlaywrightBrowserAdapter, PlaywrightBrowserError
from harness.contracts.v1.browser import BrowserRenderRequest

CID = "corr-test-0001"
HTML = "<html><head><title>Rendered title</title><style>x</style></head><body><script>bad()</script><main>Hello rendered world</main></body></html>"


def make_adapter(handler, *, max_retries=0):
    client=httpx.AsyncClient(transport=httpx.MockTransport(handler),base_url="http://playwright.test")
    return PlaywrightBrowserAdapter(base_url="http://playwright.test",timeout=httpx.Timeout(1.0),max_retries=max_retries,retry_backoff_ms=0,correlation_id_header="X-Correlation-ID",client=client)


def render_request(url="https://example.com/app"):
    return BrowserRenderRequest(url=url,timeout_ms=5000,wait_after_load_ms=250,check_selector="#app",correlation_id=CID)


def payload(url="https://example.com/app"):
    return {"content":HTML,"pageStatusCode":200,"contentType":"text/html","url":url,"etag":"abc"}


def run(coro): return asyncio.run(coro)


def test_render_success_maps_request_and_normalizes_html_text_and_metadata():
    seen=[]
    def handler(request): seen.append(request); return httpx.Response(200,json=payload())
    response=run(make_adapter(handler).render(render_request()))
    assert response.status_code==200 and response.title=="Rendered title"
    assert "Hello rendered world" in response.text and "bad()" not in response.text
    assert response.metadata["contentType"]=="text/html" and response.metadata["etag"]=="abc" and response.correlation_id==CID
    outbound=seen[0]; assert outbound.url.path=="/scrape" and outbound.headers["X-Correlation-ID"]==CID
    assert json.loads(outbound.content)=={"url":"https://example.com/app","wait_after_load":250,"timeout":5000,"check_selector":"#app"}


def test_private_target_is_rejected_before_request():
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; return httpx.Response(200,json=payload())
    with pytest.raises(PlaywrightBrowserError,match="egress policy"): run(make_adapter(handler).render(render_request("http://192.168.1.10/")))
    assert calls==0


def test_private_redirected_final_url_is_rejected():
    def handler(request): return httpx.Response(200,json=payload("http://169.254.169.254/latest"))
    with pytest.raises(PlaywrightBrowserError,match="egress policy"): run(make_adapter(handler).render(render_request()))


@pytest.mark.parametrize("status",[400,401,403,404])
def test_deterministic_api_errors_are_not_retried(status):
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; return httpx.Response(status,json={"error":"bad"})
    with pytest.raises(PlaywrightBrowserError,match=f"HTTP {status}"): run(make_adapter(handler,max_retries=2).render(render_request()))
    assert calls==1


@pytest.mark.parametrize("status",[408,429,500,503])
def test_retryable_api_errors_are_bounded(status):
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; return httpx.Response(status,json={"error":"temporary"})
    with pytest.raises(PlaywrightBrowserError,match=f"HTTP {status}"): run(make_adapter(handler,max_retries=1).render(render_request()))
    assert calls==2


def test_transport_timeout_retries_then_exhausts():
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; raise httpx.ReadTimeout("timeout",request=request)
    with pytest.raises(PlaywrightBrowserError,match="transport error"): run(make_adapter(handler,max_retries=2).render(render_request()))
    assert calls==3


def test_malformed_and_non_object_json_are_rejected():
    def malformed(request): return httpx.Response(200,content=b"bad",headers={"content-type":"application/json"})
    with pytest.raises(PlaywrightBrowserError,match="malformed JSON"): run(make_adapter(malformed).render(render_request()))
    def non_object(request): return httpx.Response(200,json=[])
    with pytest.raises(PlaywrightBrowserError,match="non-object"): run(make_adapter(non_object).render(render_request()))


def test_target_page_error_is_preserved_as_page_status_and_metadata():
    data=payload(); data["pageStatusCode"]=403; data["pageError"]="Forbidden"
    def handler(request): return httpx.Response(200,json=data)
    response=run(make_adapter(handler).render(render_request()))
    assert response.status_code==403 and response.metadata["pageError"]=="Forbidden"


def test_unsafe_correlation_id_is_rejected_before_request():
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; return httpx.Response(200,json=payload())
    request=render_request(); object.__setattr__(request,"correlation_id","bad\r\n")
    with pytest.raises(PlaywrightBrowserError,match="correlation ID"): run(make_adapter(handler).render(request))
    assert calls==0
