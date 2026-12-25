import asyncio

import httpx
import pytest

from harness.adapters.searxng import SearxngSearchAdapter, SearxngSearchError
from harness.contracts.v1.search import SearchRequest

CORRELATION_ID = "corr-test-0001"


def make_adapter(handler, *, max_retries=0):
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://searxng.test")
    adapter = SearxngSearchAdapter(
        base_url="http://searxng.test",
        timeout=httpx.Timeout(1.0),
        max_retries=max_retries,
        retry_backoff_ms=0,
        correlation_id_header="X-Correlation-ID",
        client=client,
    )
    return adapter


def search_request(**overrides):
    values = {
        "query": "test query",
        "max_results": 3,
        "safe_search": True,
        "correlation_id": CORRELATION_ID,
    }
    values.update(overrides)
    return SearchRequest(**values)


def run_search(adapter, request):
    return asyncio.run(adapter.search(request))


def valid_payload(results=None):
    return {
        "query": "test query",
        "results": results
        if results is not None
        else [
            {
                "url": "https://example.com/one",
                "title": "One",
                "content": "first result",
                "engine": "duckduckgo",
            },
            {
                "url": "https://example.org/two",
                "title": "Two",
                "content": "second result",
                "engine": "brave",
            },
        ],
    }


def test_success_gets_search_json_and_normalizes_results():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=valid_payload())

    adapter = make_adapter(handler)
    response = run_search(adapter, search_request())

    assert response.provider == "searxng"
    assert response.correlation_id == CORRELATION_ID
    assert response.took_ms >= 0
    assert len(response.results) == 2
    assert response.results[0].title == "One"
    assert str(response.results[0].url) == "https://example.com/one"
    assert response.results[0].snippet == "first result"
    assert response.results[0].engine == "duckduckgo"

    assert len(seen) == 1
    outbound = seen[0]
    assert outbound.method == "GET"
    assert outbound.url.path == "/search"
    assert outbound.url.params["q"] == "test query"
    assert outbound.url.params["format"] == "json"
    assert outbound.url.params["safesearch"] == "1"
    assert outbound.url.params["pageno"] == "1"
    assert outbound.headers["X-Correlation-ID"] == CORRELATION_ID


def test_safe_search_false_maps_to_zero():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=valid_payload())

    adapter = make_adapter(handler)
    run_search(adapter, search_request(safe_search=False))
    assert seen[0].url.params["safesearch"] == "0"


def test_max_results_is_enforced_client_side():
    payload = valid_payload(
        [
            {
                "url": f"https://example.com/{index}",
                "title": f"Result {index}",
                "content": f"content {index}",
                "engine": "duckduckgo",
            }
            for index in range(1, 5)
        ]
    )

    def handler(request):
        return httpx.Response(200, json=payload)

    adapter = make_adapter(handler)
    response = run_search(adapter, search_request(max_results=2))
    assert len(response.results) == 2
    assert [item.title for item in response.results] == ["Result 1", "Result 2"]


def test_engine_falls_back_to_first_engines_entry():
    payload = valid_payload(
        [
            {
                "url": "https://example.com/fallback",
                "title": "Fallback",
                "content": "content",
                "engines": ["mojeek", "duckduckgo"],
            }
        ]
    )

    def handler(request):
        return httpx.Response(200, json=payload)

    adapter = make_adapter(handler)
    response = run_search(adapter, search_request())
    assert response.results[0].engine == "mojeek"


def test_http_403_is_not_retried():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(403, json={"error": "format forbidden"})

    adapter = make_adapter(handler, max_retries=3)
    with pytest.raises(SearxngSearchError, match="HTTP 403"):
        run_search(adapter, search_request())
    assert calls == 1


@pytest.mark.parametrize("status", [408, 429, 500, 503])
def test_retryable_status_is_retried_within_bound(status):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(status, json={"error": "temporary"})

    adapter = make_adapter(handler, max_retries=1)
    with pytest.raises(SearxngSearchError, match=f"HTTP {status}"):
        run_search(adapter, search_request())
    assert calls == 2


def test_transport_timeout_is_retried_then_raises_after_exhaustion():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.ConnectTimeout("timeout", request=request)

    adapter = make_adapter(handler, max_retries=2)
    with pytest.raises(SearxngSearchError, match="transport error"):
        run_search(adapter, search_request())
    assert calls == 3


def test_retryable_failure_can_succeed_on_retry():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, json={"error": "slow down"})
        return httpx.Response(200, json=valid_payload())

    adapter = make_adapter(handler, max_retries=1)
    response = run_search(adapter, search_request())
    assert calls == 2
    assert len(response.results) == 2


def test_malformed_json_is_rejected():
    def handler(request):
        return httpx.Response(200, content=b"not-json", headers={"content-type": "application/json"})

    adapter = make_adapter(handler)
    with pytest.raises(SearxngSearchError, match="malformed JSON"):
        run_search(adapter, search_request())


def test_non_object_json_is_rejected():
    def handler(request):
        return httpx.Response(200, json=[])

    adapter = make_adapter(handler)
    with pytest.raises(SearxngSearchError, match="non-object"):
        run_search(adapter, search_request())


def test_missing_results_list_is_rejected():
    def handler(request):
        return httpx.Response(200, json={"results": {}})

    adapter = make_adapter(handler)
    with pytest.raises(SearxngSearchError, match="missing results list"):
        run_search(adapter, search_request())


def test_private_loopback_link_local_and_metadata_result_urls_are_filtered():
    payload = valid_payload(
        [
            {"url": "http://127.0.0.1/internal", "title": "loopback", "content": "", "engine": "bad"},
            {"url": "http://10.0.0.8/internal", "title": "private", "content": "", "engine": "bad"},
            {"url": "http://169.254.169.254/latest/meta-data", "title": "metadata", "content": "", "engine": "bad"},
            {"url": "http://192.168.1.20/internal", "title": "private", "content": "", "engine": "bad"},
            {"url": "https://example.com/allowed", "title": "Allowed", "content": "safe", "engine": "good"},
        ]
    )

    def handler(request):
        return httpx.Response(200, json=payload)

    adapter = make_adapter(handler)
    response = run_search(adapter, search_request())
    assert len(response.results) == 1
    assert response.results[0].title == "Allowed"
    assert response.results[0].engine == "good"


def test_invalid_scheme_and_credential_result_urls_are_filtered():
    payload = valid_payload(
        [
            {"url": "ftp://example.com/file", "title": "ftp", "content": "", "engine": "bad"},
            {"url": "https://user:pass@example.com/private", "title": "creds", "content": "", "engine": "bad"},
            {"url": "https://example.com/valid", "title": "Valid", "content": "safe", "engine": "good"},
        ]
    )

    def handler(request):
        return httpx.Response(200, json=payload)

    adapter = make_adapter(handler)
    response = run_search(adapter, search_request())
    assert len(response.results) == 1
    assert str(response.results[0].url) == "https://example.com/valid"


def test_results_with_missing_required_fields_are_filtered():
    payload = valid_payload(
        [
            {"url": "https://example.com/missing-title", "content": "missing title", "engine": "bad"},
            {"url": "https://example.com/missing-engine", "title": "Missing engine", "content": ""},
            {"url": "https://example.com/valid", "title": "Valid", "content": "safe", "engine": "good"},
        ]
    )

    def handler(request):
        return httpx.Response(200, json=payload)

    adapter = make_adapter(handler)
    response = run_search(adapter, search_request())
    assert len(response.results) == 1
    assert response.results[0].title == "Valid"


def test_unsafe_correlation_id_is_rejected_before_any_http_request():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=valid_payload())

    adapter = make_adapter(handler)
    with pytest.raises(SearxngSearchError, match="correlation ID"):
        run_search(adapter, search_request(correlation_id="bad id\r\n"))
    assert calls == 0
