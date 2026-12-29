import asyncio
import json

import httpx
import pytest

from harness.adapters.firecrawl import FirecrawlScrapeError, FirecrawlScraperAdapter
from harness.contracts.v1.scraper import CrawlRequest, ScrapeRequest

CID = "corr-test-0001"


def make_adapter(handler, *, max_retries=0):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://firecrawl.test")
    return FirecrawlScraperAdapter(
        base_url="http://firecrawl.test", token="secret-token", timeout=httpx.Timeout(1.0),
        max_retries=max_retries, retry_backoff_ms=0, crawl_poll_interval_ms=1,
        correlation_id_header="X-Correlation-ID", client=client,
    )


def scrape_request(url="https://example.com/page"):
    return ScrapeRequest(url=url, formats=["markdown", "html", "raw_html", "links"], timeout_ms=5000, correlation_id=CID)


def scrape_doc(url="https://example.com/page", warning=None, links=None):
    doc = {
        "markdown": "# Example", "html": "<html></html>", "rawHtml": "<html>raw</html>",
        "links": links if links is not None else ["https://example.com/about"],
        "metadata": {"url": url, "sourceURL": "https://example.com/page", "statusCode": 200, "title": "Example", "contentType": "text/html"},
    }
    if warning: doc["warning"] = warning
    return doc


def run(coro): return asyncio.run(coro)


def test_scrape_success_maps_request_and_normalizes_response():
    seen=[]
    def handler(request):
        seen.append(request); return httpx.Response(200,json={"success":True,"data":scrape_doc()})
    response=run(make_adapter(handler).scrape(scrape_request()))
    assert response.status_code==200 and response.title=="Example" and response.markdown=="# Example"
    assert response.html=="<html></html>" and [str(u) for u in response.links]==["https://example.com/about"] and not response.requires_js
    outbound=seen[0]; assert outbound.url.path=="/v2/scrape"
    assert outbound.headers["authorization"]=="Bearer secret-token" and outbound.headers["X-Correlation-ID"]==CID
    payload=json.loads(outbound.content); assert payload["formats"]==["markdown","html","rawHtml","links"] and payload["timeout"]==5000 and payload["onlyMainContent"] is True


def test_scrape_javascript_warning_creates_structured_escalation():
    def handler(request):
        return httpx.Response(200,json={"success":True,"data":scrape_doc(warning="This page builds its content with JavaScript, so this result is probably incomplete.")})
    response=run(make_adapter(handler).scrape(scrape_request()))
    assert response.requires_js and response.javascript_escalation.recommended_action=="playwright_render"


def test_private_target_is_rejected_before_request():
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; return httpx.Response(200,json={})
    with pytest.raises(FirecrawlScrapeError,match="egress policy"):
        run(make_adapter(handler).scrape(scrape_request("http://127.0.0.1/admin")))
    assert calls==0


def test_redirected_private_final_url_is_rejected():
    def handler(request):
        return httpx.Response(200,json={"success":True,"data":scrape_doc(url="http://169.254.169.254/latest")})
    with pytest.raises(FirecrawlScrapeError,match="denied or missing final URL"):
        run(make_adapter(handler).scrape(scrape_request()))


def test_private_extracted_links_are_filtered():
    links=["http://10.0.0.2/private","not-a-url","https://example.com/good"]
    def handler(request): return httpx.Response(200,json={"success":True,"data":scrape_doc(links=links)})
    response=run(make_adapter(handler).scrape(scrape_request()))
    assert [str(u) for u in response.links]==["https://example.com/good"]


@pytest.mark.parametrize("status",[400,401,403])
def test_deterministic_api_errors_are_not_retried(status):
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; return httpx.Response(status,json={"error":"bad"})
    with pytest.raises(FirecrawlScrapeError,match=f"HTTP {status}"): run(make_adapter(handler,max_retries=2).scrape(scrape_request()))
    assert calls==1


@pytest.mark.parametrize("status",[408,429,500,503])
def test_retryable_api_errors_are_bounded(status):
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; return httpx.Response(status,json={"error":"temporary"})
    with pytest.raises(FirecrawlScrapeError,match=f"HTTP {status}"): run(make_adapter(handler,max_retries=1).scrape(scrape_request()))
    assert calls==2


def test_transport_error_retries_then_exhausts():
    calls=0
    def handler(request):
        nonlocal calls; calls+=1; raise httpx.ConnectTimeout("timeout",request=request)
    with pytest.raises(FirecrawlScrapeError,match="transport error"): run(make_adapter(handler,max_retries=2).scrape(scrape_request()))
    assert calls==3


def test_malformed_json_and_unsuccessful_envelope_are_rejected():
    def bad_json(request): return httpx.Response(200,content=b"bad",headers={"content-type":"application/json"})
    with pytest.raises(FirecrawlScrapeError,match="malformed JSON"): run(make_adapter(bad_json).scrape(scrape_request()))
    def unsuccessful(request): return httpx.Response(200,json={"success":False,"error":"no"})
    with pytest.raises(FirecrawlScrapeError,match="unsuccessful"): run(make_adapter(unsuccessful).scrape(scrape_request()))


def test_crawl_submits_polls_and_normalizes_completed_pages():
    seen=[]
    def handler(request):
        seen.append(request)
        if request.url.path=="/v2/crawl" and request.method=="POST": return httpx.Response(200,json={"success":True,"id":"job-1"})
        return httpx.Response(200,json={"success":True,"status":"completed","data":[scrape_doc()]})
    request=CrawlRequest(start_url="https://example.com",max_pages=2,formats=["markdown"],timeout_ms=1000,correlation_id=CID)
    response=run(make_adapter(handler).crawl(request))
    assert response.completed and len(response.pages)==1 and response.pages[0].title=="Example"
    payload=json.loads(seen[0].content); assert payload["limit"]==2 and payload["scrapeOptions"]["formats"]==["markdown"]
    assert seen[1].url.path=="/v2/crawl/job-1"


def test_crawl_failed_status_raises():
    def handler(request):
        if request.method=="POST": return httpx.Response(200,json={"success":True,"id":"job-1"})
        return httpx.Response(200,json={"success":True,"status":"failed","data":[]})
    request=CrawlRequest(start_url="https://example.com",max_pages=1,formats=["markdown"],timeout_ms=1000,correlation_id=CID)
    with pytest.raises(FirecrawlScrapeError,match="did not complete"): run(make_adapter(handler).crawl(request))
