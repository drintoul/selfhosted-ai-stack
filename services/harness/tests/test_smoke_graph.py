import asyncio

from harness.adapters.base import AdapterError
from harness.adapters.browser import BrowserAdapter
from harness.adapters.inference import InferenceAdapter
from harness.adapters.scraper import ScraperAdapter
from harness.adapters.search import SearchAdapter
from harness.agents.smoke_graph import build_smoke_graph
from harness.agents.smoke_nodes import _result_relevance_score, _select_relevant_content, research_queries_from_planner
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
    def __init__(self, results=None, error=None, results_by_query=None):
        self.results = results if results is not None else [SearchResult(title="Example", url=URL, snippet="snippet", engine="test", position=1)]
        self.error = error
        self.results_by_query = results_by_query or {}
        self.requests = []

    async def search(self, request):
        self.requests.append(request)
        if self.error: raise AdapterError(self.error)
        return SearchResponse(provider="test", results=self.results_by_query.get(request.query, self.results), took_ms=1, correlation_id=request.correlation_id)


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
    def __init__(self, error=None, planner_content='["test query"]'):
        self.error = error
        self.planner_content = planner_content
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        if self.error: raise AdapterError(self.error)
        content = self.planner_content if request.role is ModelRole.ROUTER else "Grounded smoke synthesis."
        return InferenceResponse(role=request.role, model="configured-test-model", content=content, prompt_tokens=10, completion_tokens=5, correlation_id=request.correlation_id)

    async def embed(self, request):
        return EmbeddingResponse(model="configured-test-embedding-model", embeddings=[[0.0] for _ in request.inputs])


def initial_state(query="test query") -> SmokeGraphState:
    return {
        "query": query,
        "correlation_id": CID,
        "research_queries": [],
        "planner_status": None,
        "search_results": [],
        "selected_url": None,
        "selected_urls": [],
        "selected_sources": [],
        "extracted_content": None,
        "source_documents": [],
        "source_adapter": None,
        "synthesis": None,
        "errors": [],
        "step_trace": [],
        "status": None,
    }


def run_graph(search=None, scraper=None, browser=None, inference=None, query="test query"):
    search = search or RecordingSearchAdapter()
    scraper = scraper or RecordingScraperAdapter()
    browser = browser or RecordingBrowserAdapter()
    inference = inference or RecordingInferenceAdapter()
    budget = ExecutionBudget(max_steps=12, wall_clock_timeout_ms=30000, crawl_cap=5)
    graph = build_smoke_graph(budget=budget, search_adapter=search, scraper_adapter=scraper, browser_adapter=browser, inference_adapter=inference)
    result = asyncio.run(graph.ainvoke(initial_state(query)))
    return result, budget, search, scraper, browser, inference


def trace_nodes(result):
    return [step["node"] for step in result["step_trace"]]


def test_happy_path_search_scrape_inference_success():
    result, budget, search, scraper, browser, inference = run_graph()
    assert result["status"] == "ok"
    assert str(result["selected_url"]) == URL
    assert result["source_adapter"] == "scrape"
    assert "Grounded source content." in result["extracted_content"]
    assert result["synthesis"] == "Grounded smoke synthesis."
    assert result["errors"] == []
    assert trace_nodes(result) == ["plan_node", "search_node", "extract_node", "synthesize_node", "success_node"]
    assert len(search.requests) == len(scraper.requests) == 1
    assert len(inference.requests) == 2
    assert browser.requests == []
    assert inference.requests[0].role is ModelRole.ROUTER
    assert inference.requests[1].role is ModelRole.SYNTHESIZER
    assert inference.requests[0].temperature == 0
    assert budget.steps_used == 4


def test_scrape_failure_falls_back_to_browser_and_preserves_correlation():
    scraper = RecordingScraperAdapter(mode="error")
    result, budget, search, scraper, browser, inference = run_graph(scraper=scraper)
    assert result["status"] == "ok"
    assert result["source_adapter"] == "browser"
    assert "Rendered source content." in result["extracted_content"]
    assert any(error["recoverable"] and "scrape" in error["message"] for error in result["errors"])
    assert len(browser.requests) == 1
    seen = [search.requests[0].correlation_id, scraper.requests[0].correlation_id, browser.requests[0].correlation_id, inference.requests[-1].correlation_id]
    assert seen == [CID, CID, CID, CID]


def test_javascript_or_empty_scrape_content_falls_back_to_browser():
    for mode in ["javascript", "empty"]:
        result, _, _, _, browser, inference = run_graph(scraper=RecordingScraperAdapter(mode=mode))
        assert result["status"] == "ok"
        assert result["source_adapter"] == "browser"
        assert len(browser.requests) == 1
        assert len(inference.requests) == 2


def test_empty_search_routes_to_terminal_error_without_downstream_calls():
    result, _, search, scraper, browser, inference = run_graph(search=RecordingSearchAdapter(results=[]))
    assert result["status"] == "error"
    assert result["selected_url"] is None
    assert result["synthesis"] is None
    assert trace_nodes(result) == ["plan_node", "search_node", "error_node"]
    assert scraper.requests == browser.requests == []
    assert len(inference.requests) == 1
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
    assert scraper.requests == browser.requests == []
    assert len(inference.requests) == 1


def test_scrape_and_browser_failure_routes_to_terminal_error_without_inference():
    result, _, _, scraper, browser, inference = run_graph(scraper=RecordingScraperAdapter(mode="error"), browser=RecordingBrowserAdapter(mode="error"))
    assert result["status"] == "error"
    assert result["source_adapter"] is None
    assert result["synthesis"] is None
    assert len(scraper.requests) == len(browser.requests) == 1
    assert len(inference.requests) == 1
    assert trace_nodes(result) == ["plan_node", "search_node", "extract_node", "error_node"]


def test_inference_failure_routes_to_terminal_error():
    result, _, _, _, _, inference = run_graph(inference=RecordingInferenceAdapter(error="model unavailable"))
    assert result["status"] == "error"
    assert result["synthesis"] is None
    assert len(inference.requests) == 2
    assert trace_nodes(result) == ["plan_node", "search_node", "extract_node", "synthesize_node", "error_node"]
    assert any(error["node"] == "synthesize_node" and not error["recoverable"] for error in result["errors"])


def test_structured_output_contains_required_smoke_fields():
    result, budget, *_ = run_graph()
    output = smoke_output_from_state(result, budget, "thread-test-0001")
    payload = output.model_dump(mode="json")
    assert payload["status"] == "ok"
    assert payload["correlation_id"] == CID
    assert payload["source_adapter"] == "scrape"
    assert payload["synthesis"] == "Grounded smoke synthesis."
    assert payload["steps_used"] == 4
    assert payload["search_result_count"] == 1
    assert payload["research_queries"] == ["test query"]
    assert payload["planner_status"] == "model"
    assert payload["selected_urls"] == [URL]
    assert payload["source_documents"][0]["research_query"] == "test query"
    assert payload["source_documents"][0]["chars"] == len("Grounded source content.")
    assert payload["extracted_content_chars"] == len(result["extracted_content"])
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
    assert len(inference.requests) == 1
    assert trace_nodes(result) == ["plan_node", "search_node", "error_node"]
    assert any("budget exhausted" in error["message"] for error in result["errors"])


def test_comparative_planner_queries_extract_multiple_sources():
    planner = RecordingInferenceAdapter(planner_content='["Miami Princess ships", "Fort Lauderdale Princess ships"]')
    results_by_query = {
        "Miami Princess ships": [SearchResult(title="Miami source", url="https://example.com/miami", snippet="", engine="test", position=1)],
        "Fort Lauderdale Princess ships": [SearchResult(title="Fort Lauderdale source", url="https://example.com/fort-lauderdale", snippet="", engine="test", position=1)],
        "test query": [],
    }
    search = RecordingSearchAdapter(results=[], results_by_query=results_by_query)
    result, budget, search, scraper, browser, inference = run_graph(search=search, inference=planner)
    assert result["status"] == "ok"
    assert result["planner_status"] == "model"
    assert result["research_queries"] == ["Miami Princess ships", "Fort Lauderdale Princess ships", "test query"]
    assert len(search.requests) == 3
    assert len(scraper.requests) == 2
    assert browser.requests == []
    assert len(result["selected_sources"]) == 2
    assert len(result["source_documents"]) == 2
    assert [document["index"] for document in result["source_documents"]] == [1, 2]
    assert result["source_documents"][0]["research_query"] == "Miami Princess ships"
    assert result["source_documents"][1]["research_query"] == "Fort Lauderdale Princess ships"
    synthesis_request = inference.requests[-1]
    assert synthesis_request.role is ModelRole.SYNTHESIZER
    assert "Cite factual claims with [Source N]" in synthesis_request.messages[0].content
    assert "Source 1" in synthesis_request.messages[1].content
    assert "Source 2" in synthesis_request.messages[1].content
    assert budget.steps_used == 4


def test_planner_parse_fallback_still_extracts_multiple_results_from_original_query():
    planner = RecordingInferenceAdapter(planner_content="I cannot produce JSON")
    results = [
        SearchResult(title="First", url="https://example.com/first", snippet="", engine="test", position=1),
        SearchResult(title="Second", url="https://example.com/second", snippet="", engine="test", position=2),
    ]
    result, _, search, scraper, browser, inference = run_graph(search=RecordingSearchAdapter(results=results), inference=planner)
    assert result["status"] == "ok"
    assert result["planner_status"] == "fallback_parse"
    assert result["research_queries"] == ["test query"]
    assert len(search.requests) == 1
    assert len(scraper.requests) == 2
    assert len(result["source_documents"]) == 2
    assert result["selected_url"] == "https://example.com/first"
    assert [str(url) for url in result["selected_urls"]] == ["https://example.com/first", "https://example.com/second"]


def test_unmarked_multiline_planner_prose_does_not_become_queries():
    queries, status = research_queries_from_planner("First prose line\nSecond prose line", "test query")
    assert status == "fallback_parse"
    assert queries == ["test query"]


def test_result_relevance_can_outrank_higher_positioned_generic_result():
    results = [
        SearchResult(title="Florida cruise ports overview", url="https://example.com/florida", snippet="A general comparison of Florida ports and terminals.", engine="test", position=1),
        SearchResult(title="Cruises from Miami", url="https://example.com/miami-princess", snippet="Princess ships dock at Port Miami; see ships sailing from Miami.", engine="test", position=4),
    ]
    planner = RecordingInferenceAdapter(planner_content="not json")
    result, _, _, _, _, _ = run_graph(search=RecordingSearchAdapter(results=results), inference=planner, query="how many princess cruise ships dock in miami")
    assert result["status"] == "ok"
    assert result["selected_url"] == "https://example.com/miami-princess"


def test_result_relevance_prefers_official_entity_domain_and_penalizes_social_results():
    query = "princess ships sailing from fort lauderdale"
    official = SearchResult(title="Cruises From Fort Lauderdale, Florida", url="https://www.princess.com/cruise-destinations/departure-ports/cruises-from-fort-lauderdale", snippet="Fort Lauderdale sailings.", engine="test", position=1)
    aggregator = SearchResult(title="Princess Cruises from Fort Lauderdale", url="https://www.tripadvisor.com/Princess-Cruises-from-Fort-Lauderdale", snippet="Princess Cruises from Fort Lauderdale; 10 Night Cruise to the Eastern Caribbean.", engine="test", position=2)
    social = SearchResult(title="Princess ships sailing from Fort Lauderdale", url="https://www.facebook.com/example/posts/1", snippet="Princess ships sailing from Fort Lauderdale.", engine="test", position=3)
    assert _result_relevance_score(official, query) > _result_relevance_score(aggregator, query)
    assert _result_relevance_score(social, query) < _result_relevance_score(aggregator, query)


def test_relevant_window_selection_bypasses_long_navigation_prefix():
    navigation = "navigation princess cruises links\n" * 260
    evidence = "Main answer: Princess ships sailing from Miami include the relevant Miami ships and schedule details."
    trailing = "footer princess cruises\n" * 260
    selected = _select_relevant_content(navigation + evidence + trailing, "princess ships sailing from miami", 3000)
    assert len(selected) <= 3000
    assert evidence in selected
    assert "source excerpt omitted" in selected


def test_relevant_window_selection_ignores_markdown_link_targets():
    navigation = "".join(f"[Princess ships Miami](https://example.com/princess/ships/miami/{index})\n" for index in range(180))
    evidence = "Main answer: Princess ships sailing from Miami include the relevant Miami ships and schedule details."
    trailing = "footer text without query terms\n" * 180
    selected = _select_relevant_content(navigation + evidence + trailing, "princess ships sailing from miami", 3000)
    assert evidence in selected
    assert "[Princess ships Miami](https://example.com/princess/ships/miami/0)" not in selected
