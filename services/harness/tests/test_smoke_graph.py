import asyncio

from harness.adapters.base import AdapterError
from harness.adapters.browser import BrowserAdapter
from harness.adapters.inference import InferenceAdapter
from harness.adapters.scraper import ScraperAdapter
from harness.adapters.search import SearchAdapter
from harness.agents.smoke_graph import build_smoke_graph
from harness.agents.smoke_state import SmokeGraphState
from harness.contracts.v1.browser import BrowserRenderResponse
from harness.contracts.v1.inference import EmbeddingResponse, InferenceResponse, ModelRole
from harness.contracts.v1.scraper import CrawlResponse, ScrapeResponse
from harness.contracts.v1.search import SearchResponse, SearchResult
from harness.policy.budgets import ExecutionBudget
from harness.smoke import smoke_output_from_state

CID = "smoke-test-0001"
URL = "https://example.com/article"


class RecordingSearchAdapter(SearchAdapter):
    def __init__(self, results=None, error=None):
        self.results = results if results is not None else [SearchResult(title="Example", url=URL, snippet="snippet", engine="test", position=1)]
        self.error = error
        self.requests = []

    async def search(self, request):
        self.requests.append(request)
        if self.error: raise AdapterError(self.error)
        return SearchResponse(provider="test", results=self.results, took_ms=1, correlation_id=request.correlation_id)


class RecordingScraperAdapter(ScraperAdapter):
    def __init__(self, mode="success"):
        self.mode = mode
        self.requests = []

    async def scrape(self, request):
        self.requests.append(request)
        if self.mode == "error": raise AdapterError("scrape unavailable")
        if self.mode == "empty":
            return ScrapeResponse(url=request.url, status_code=200, markdown="", html="", requires_js=False, correlation_id=request.correlation_id)
        if self.mode == "javascript":
            return ScrapeResponse(
                url=request.url, status_code=200, markdown="shell", requires_js=True,
                javascript_escalation={"reason":"javascript_rendering_required","recommended_action":"playwright_render","confidence":"medium"},
                correlation_id=request.correlation_id,
            )
        return ScrapeResponse(url=request.url, status_code=200, title="Example", markdown="Grounded source content.", html=None, requires_js=False, correlation_id=request.correlation_id)

    async def crawl(self, request):
        page = ScrapeResponse(url=request.start_url, status_code=200, requires_js=False)
        return CrawlResponse(start_url=request.start_url, pages=[page], completed=True, requires_js=False)


class RecordingBrowserAdapter(BrowserAdapter):
    def __init__(self, mode="success"):
        self.mode = mode
        self.requests = []

    async def render(self, request):
        self.requests.append(request)
        if self.mode == "error": raise AdapterError("browser unavailable")
        if self.mode == "empty":
            return BrowserRenderResponse(url=request.url, status_code=200, html="<html></html>", text="", correlation_id=request.correlation_id)
        return BrowserRenderResponse(url=request.url, status_code=200, title="Rendered", html="<html>Rendered source content.</html>", text="Rendered source content.", correlation_id=request.correlation_id)


class RecordingInferenceAdapter(InferenceAdapter):
    def __init__(self, error=None):
        self.error = error
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        if self.error: raise AdapterError(self.error)
        return InferenceResponse(role=request.role, model="configured-test-model", content="Grounded smoke synthesis.", prompt_tokens=10, completion_tokens=5, correlation_id=request.correlation_id)

    async def embed(self, request):
        return EmbeddingResponse(model="configured-test-embedding-model", embeddings=[[0.0] for _ in request.inputs])


def initial_state() -> SmokeGraphState:
    return {
        "query": "test query",
        "correlation_id": CID,
        "search_results": [],
        "selected_url": None,
        "extracted_content": None,
        "source_adapter": None,
        "synthesis": None,
        "errors": [],
        "step_trace": [],
        "status": None,
    }


def run_graph(search=None, scraper=None, browser=None, inference=None):
    search = search or RecordingSearchAdapter()
    scraper = scraper or RecordingScraperAdapter()
    browser = browser or RecordingBrowserAdapter()
    inference = inference or RecordingInferenceAdapter()
    budget = ExecutionBudget(max_steps=12, wall_clock_timeout_ms=30000, crawl_cap=5)
    graph = build_smoke_graph(budget=budget, search_adapter=search, scraper_adapter=scraper, browser_adapter=browser, inference_adapter=inference)
    result = asyncio.run(graph.ainvoke(initial_state()))
    return result, budget, search, scraper, browser, inference


def trace_nodes(result):
    return [step["node"] for step in result["step_trace"]]


def test_happy_path_search_scrape_inference_success():
    result, budget, search, scraper, browser, inference = run_graph()
    assert result["status"] == "ok"
    assert str(result["selected_url"]) == URL
    assert result["source_adapter"] == "scrape"
    assert result["extracted_content"] == "Grounded source content."
    assert result["synthesis"] == "Grounded smoke synthesis."
    assert result["errors"] == []
    assert trace_nodes(result) == ["search_node", "extract_node", "synthesize_node", "success_node"]
    assert len(search.requests) == len(scraper.requests) == len(inference.requests) == 1
    assert browser.requests == []
    assert inference.requests[0].role is ModelRole.SYNTHESIZER
    assert inference.requests[0].temperature == 0
    assert budget.steps_used == 3


def test_scrape_failure_falls_back_to_browser_and_preserves_correlation():
    scraper = RecordingScraperAdapter(mode="error")
    result, budget, search, scraper, browser, inference = run_graph(scraper=scraper)
    assert result["status"] == "ok"
    assert result["source_adapter"] == "browser"
    assert result["extracted_content"] == "Rendered source content."
    assert any(error["recoverable"] and "scrape" in error["message"] for error in result["errors"])
    assert len(browser.requests) == 1
    seen = [search.requests[0].correlation_id, scraper.requests[0].correlation_id, browser.requests[0].correlation_id, inference.requests[0].correlation_id]
    assert seen == [CID, CID, CID, CID]


def test_javascript_or_empty_scrape_content_falls_back_to_browser():
    for mode in ["javascript", "empty"]:
        result, _, _, _, browser, inference = run_graph(scraper=RecordingScraperAdapter(mode=mode))
        assert result["status"] == "ok"
        assert result["source_adapter"] == "browser"
        assert len(browser.requests) == 1
        assert len(inference.requests) == 1


def test_empty_search_routes_to_terminal_error_without_downstream_calls():
    result, _, search, scraper, browser, inference = run_graph(search=RecordingSearchAdapter(results=[]))
    assert result["status"] == "error"
    assert result["selected_url"] is None
    assert result["synthesis"] is None
    assert trace_nodes(result) == ["search_node", "error_node"]
    assert scraper.requests == browser.requests == inference.requests == []
    assert any(error["node"] == "search_node" and not error["recoverable"] for error in result["errors"])


def test_ssrf_blocked_search_results_are_independently_rejected():
    blocked = [
        SearchResult(title="loopback", url="http://127.0.0.1/admin", snippet="", engine="test", position=1),
        SearchResult(title="metadata", url="http://169.254.169.254/latest", snippet="", engine="test", position=2),
        SearchResult(title="private", url="http://192.168.1.20/", snippet="", engine="test", position=3),
    ]
    result, _, _, scraper, browser, inference = run_graph(search=RecordingSearchAdapter(results=blocked))
    assert result["status"] == "error"
    assert result["selected_url"] is None
    assert len(result["search_results"]) == 3
    assert sum(1 for error in result["errors"] if error["recoverable"]) == 3
    assert scraper.requests == browser.requests == inference.requests == []


def test_scrape_and_browser_failure_routes_to_terminal_error_without_inference():
    result, _, _, scraper, browser, inference = run_graph(scraper=RecordingScraperAdapter(mode="error"), browser=RecordingBrowserAdapter(mode="error"))
    assert result["status"] == "error"
    assert result["source_adapter"] is None
    assert result["synthesis"] is None
    assert len(scraper.requests) == len(browser.requests) == 1
    assert inference.requests == []
    assert trace_nodes(result) == ["search_node", "extract_node", "error_node"]


def test_inference_failure_routes_to_terminal_error():
    result, _, _, _, _, inference = run_graph(inference=RecordingInferenceAdapter(error="model unavailable"))
    assert result["status"] == "error"
    assert result["synthesis"] is None
    assert len(inference.requests) == 1
    assert trace_nodes(result) == ["search_node", "extract_node", "synthesize_node", "error_node"]
    assert any(error["node"] == "synthesize_node" and not error["recoverable"] for error in result["errors"])


def test_structured_output_contains_required_smoke_fields():
    result, budget, *_ = run_graph()
    output = smoke_output_from_state(result, budget, "thread-test-0001")
    payload = output.model_dump(mode="json")
    assert payload["status"] == "ok"
    assert payload["correlation_id"] == CID
    assert payload["source_adapter"] == "scrape"
    assert payload["synthesis"] == "Grounded smoke synthesis."
    assert payload["steps_used"] == 3
    assert payload["search_result_count"] == 1
    assert payload["extracted_content_chars"] == len("Grounded source content.")
    assert [step["node"] for step in payload["step_trace"]][-1] == "success_node"


def test_step_budget_exhaustion_routes_to_terminal_error_without_crashing():
    search = RecordingSearchAdapter()
    scraper = RecordingScraperAdapter()
    browser = RecordingBrowserAdapter()
    inference = RecordingInferenceAdapter()
    budget = ExecutionBudget(max_steps=1, wall_clock_timeout_ms=30000, crawl_cap=5)
    graph = build_smoke_graph(budget=budget, search_adapter=search, scraper_adapter=scraper, browser_adapter=browser, inference_adapter=inference)
    result = asyncio.run(graph.ainvoke(initial_state()))
    assert result["status"] == "error"
    assert inference.requests == []
    assert trace_nodes(result) == ["search_node", "extract_node", "error_node"]
    assert any("budget exhausted" in error["message"] for error in result["errors"])
