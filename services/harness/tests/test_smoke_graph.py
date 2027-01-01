import asyncio

from harness.adapters.base import AdapterError
from harness.adapters.browser import BrowserAdapter
from harness.adapters.inference import InferenceAdapter
from harness.adapters.scraper import ScraperAdapter
from harness.adapters.search import SearchAdapter
from harness.adapters.vector import VectorAdapter
from harness.agents.smoke_graph import build_smoke_graph
from harness.agents.smoke_nodes import _result_relevance_score, _select_relevant_content, research_queries_from_planner
from harness.agents.smoke_state import SmokeGraphState
from harness.contracts.v1.browser import BrowserRenderResponse
from harness.contracts.v1.inference import EmbeddingResponse, InferenceResponse, ModelRole
from harness.contracts.v1.scraper import CrawlResponse, ScrapeResponse
from harness.contracts.v1.search import SearchResponse, SearchResult
from harness.contracts.v1.vector import VectorCollectionStatus, VectorSearchHit, VectorSearchResponse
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
    def __init__(self, error=None, planner_content='["test query"]', evaluate_content=None):
        self.error = error
        self.planner_content = planner_content
        self.evaluate_content = evaluate_content
        self.evaluate_calls = 0
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        if self.error: raise AdapterError(self.error)
        if request.role is ModelRole.ROUTER:
            system = request.messages[0].content if request.messages else ""
            if "judge whether gathered evidence" in system and self.evaluate_content is not None:
                sequence = self.evaluate_content if isinstance(self.evaluate_content, list) else [self.evaluate_content]
                content = sequence[min(self.evaluate_calls, len(sequence) - 1)]
                self.evaluate_calls += 1
            else:
                content = self.planner_content
        else:
            content = "Grounded smoke synthesis."
        return InferenceResponse(role=request.role, model="configured-test-model", content=content, prompt_tokens=10, completion_tokens=5, correlation_id=request.correlation_id)

    async def embed(self, request):
        return EmbeddingResponse(model="configured-test-embedding-model", embeddings=[[0.0] for _ in request.inputs])


class RecordingVectorAdapter(VectorAdapter):
    def __init__(self, hits=None, error=None):
        self.hits = hits if hits is not None else []
        self.error = error
        self.requests = []

    async def search_text(self, request):
        self.requests.append(request)
        if self.error: raise AdapterError(self.error)
        return VectorSearchResponse(collection="harness_test", hits=self.hits, correlation_id=request.correlation_id)

    async def upsert_texts(self, request):
        raise AdapterError("not implemented in smoke fake")

    async def collection_status(self, correlation_id=None, collection=None):
        return VectorCollectionStatus(collection="harness_test", exists=True, points_count=0, vector_size=2, distance="Cosine", correlation_id=correlation_id)

    async def get_point_payloads(self, ids, correlation_id=None, collection=None):
        return {}

    async def delete_point_ids(self, ids, correlation_id=None, collection=None):
        raise AdapterError("not implemented in smoke fake")

    async def delete_by_metadata(self, request):
        raise AdapterError("not implemented in smoke fake")


def kb_hit(point_id="kb-point-0001", score=0.9, text="PostgreSQL stores durable LangGraph checkpoints.", metadata=None):
    return VectorSearchHit(id=point_id, score=score, text=text, metadata=metadata or {"source": "phase2-verification", "topic": "checkpointing"})


def initial_state(query="test query", max_loops=0) -> SmokeGraphState:
    return {
        "query": query,
        "correlation_id": CID,
        "research_queries": [],
        "planner_status": None,
        "max_loops": max_loops,
        "loop_count": 0,
        "tried_queries": [],
        "failed_urls": [],
        "evaluations": [],
        "search_results": [],
        "selected_url": None,
        "selected_urls": [],
        "selected_sources": [],
        "extracted_content": None,
        "source_documents": [],
        "source_adapter": None,
        "rag_hits": [],
        "rag_status": None,
        "synthesis": None,
        "errors": [],
        "step_trace": [],
        "status": None,
    }


def run_graph(search=None, scraper=None, browser=None, inference=None, vector=None, query="test query", max_loops=0):
    search = search or RecordingSearchAdapter()
    scraper = scraper or RecordingScraperAdapter()
    browser = browser or RecordingBrowserAdapter()
    inference = inference or RecordingInferenceAdapter()
    vector = vector or RecordingVectorAdapter()
    budget = ExecutionBudget(max_steps=12, wall_clock_timeout_ms=30000, crawl_cap=5)
    graph = build_smoke_graph(budget=budget, search_adapter=search, scraper_adapter=scraper, browser_adapter=browser, inference_adapter=inference, vector_adapter=vector)
    result = asyncio.run(graph.ainvoke(initial_state(query, max_loops=max_loops)))
    return result, budget, search, scraper, browser, inference, vector


def trace_nodes(result):
    return [step["node"] for step in result["step_trace"]]


def test_happy_path_search_scrape_inference_success():
    result, budget, search, scraper, browser, inference, vector = run_graph()
    assert result["status"] == "ok"
    assert str(result["selected_url"]) == URL
    assert result["source_adapter"] == "scrape"
    assert "Grounded source content." in result["extracted_content"]
    assert result["synthesis"] == "Grounded smoke synthesis."
    assert result["errors"] == []
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "extract_node", "evaluate_node", "synthesize_node", "success_node"]
    assert len(search.requests) == len(scraper.requests) == 1
    assert len(inference.requests) == 2
    assert browser.requests == []
    assert inference.requests[0].role is ModelRole.ROUTER
    assert inference.requests[1].role is ModelRole.SYNTHESIZER
    assert inference.requests[0].temperature == 0
    assert budget.steps_used == 6


def test_scrape_failure_falls_back_to_browser_and_preserves_correlation():
    scraper = RecordingScraperAdapter(mode="error")
    result, budget, search, scraper, browser, inference, vector = run_graph(scraper=scraper)
    assert result["status"] == "ok"
    assert result["source_adapter"] == "browser"
    assert "Rendered source content." in result["extracted_content"]
    assert any(error["recoverable"] and "scrape" in error["message"] for error in result["errors"])
    assert len(browser.requests) == 1
    seen = [search.requests[0].correlation_id, scraper.requests[0].correlation_id, browser.requests[0].correlation_id, inference.requests[-1].correlation_id]
    assert seen == [CID, CID, CID, CID]


def test_javascript_or_empty_scrape_content_falls_back_to_browser():
    for mode in ["javascript", "empty"]:
        result, _, _, _, browser, inference, _ = run_graph(scraper=RecordingScraperAdapter(mode=mode))
        assert result["status"] == "ok"
        assert result["source_adapter"] == "browser"
        assert len(browser.requests) == 1
        assert len(inference.requests) == 2


def test_empty_search_routes_to_terminal_error_without_downstream_calls():
    result, _, search, scraper, browser, inference, _ = run_graph(search=RecordingSearchAdapter(results=[]))
    assert result["status"] == "error"
    assert result["selected_url"] is None
    assert result["synthesis"] is None
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "evaluate_node", "error_node"]
    assert scraper.requests == browser.requests == []
    assert len(inference.requests) == 1
    assert any(error["node"] == "search_node" and not error["recoverable"] for error in result["errors"])


def test_ssrf_blocked_search_results_are_independently_rejected():
    blocked = [
        SearchResult(title="loopback", url="http://127.0.0.1/admin", snippet="", engine="test", position=1),
        SearchResult(title="metadata", url="http://169.254.169.254/latest", snippet="", engine="test", position=2),
        SearchResult(title="private", url="http://192.168.1.20/", snippet="", engine="test", position=3),
    ]
    result, _, _, scraper, browser, inference, _ = run_graph(search=RecordingSearchAdapter(results=blocked))
    assert result["status"] == "error"
    assert result["selected_url"] is None
    assert len(result["search_results"]) == 3
    assert sum(1 for error in result["errors"] if error["recoverable"]) == 3
    assert scraper.requests == browser.requests == []
    assert len(inference.requests) == 1


def test_scrape_and_browser_failure_routes_to_terminal_error_without_inference():
    result, _, _, scraper, browser, inference, _ = run_graph(scraper=RecordingScraperAdapter(mode="error"), browser=RecordingBrowserAdapter(mode="error"))
    assert result["status"] == "error"
    assert result["source_adapter"] is None
    assert result["synthesis"] is None
    assert len(scraper.requests) == len(browser.requests) == 1
    assert len(inference.requests) == 1
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "extract_node", "evaluate_node", "error_node"]


def test_inference_failure_routes_to_terminal_error():
    result, _, _, _, _, inference, _ = run_graph(inference=RecordingInferenceAdapter(error="model unavailable"))
    assert result["status"] == "error"
    assert result["synthesis"] is None
    assert len(inference.requests) == 2
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "extract_node", "evaluate_node", "synthesize_node", "error_node"]
    assert any(error["node"] == "synthesize_node" and not error["recoverable"] for error in result["errors"])


def test_structured_output_contains_required_smoke_fields():
    result, budget, *_ = run_graph()
    output = smoke_output_from_state(result, budget, "thread-test-0001")
    payload = output.model_dump(mode="json")
    assert payload["status"] == "ok"
    assert payload["correlation_id"] == CID
    assert payload["source_adapter"] == "scrape"
    assert payload["synthesis"] == "Grounded smoke synthesis."
    assert payload["steps_used"] == 6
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
    graph = build_smoke_graph(budget=budget, search_adapter=search, scraper_adapter=scraper, browser_adapter=browser, inference_adapter=inference, vector_adapter=RecordingVectorAdapter())
    result = asyncio.run(graph.ainvoke(initial_state()))
    assert result["status"] == "error"
    assert len(inference.requests) == 1
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "evaluate_node", "error_node"]
    assert any("budget exhausted" in error["message"] for error in result["errors"])


def test_comparative_planner_queries_extract_multiple_sources():
    planner = RecordingInferenceAdapter(planner_content='["Miami Princess ships", "Fort Lauderdale Princess ships"]')
    results_by_query = {
        "Miami Princess ships": [SearchResult(title="Miami source", url="https://example.com/miami", snippet="", engine="test", position=1)],
        "Fort Lauderdale Princess ships": [SearchResult(title="Fort Lauderdale source", url="https://example.com/fort-lauderdale", snippet="", engine="test", position=1)],
        "test query": [],
    }
    search = RecordingSearchAdapter(results=[], results_by_query=results_by_query)
    result, budget, search, scraper, browser, inference, vector = run_graph(search=search, inference=planner)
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
    assert "Cite factual web claims with [Source N]" in synthesis_request.messages[0].content
    assert "Source 1" in synthesis_request.messages[1].content
    assert "Source 2" in synthesis_request.messages[1].content
    assert budget.steps_used == 6


def test_planner_parse_fallback_still_extracts_multiple_results_from_original_query():
    planner = RecordingInferenceAdapter(planner_content="I cannot produce JSON")
    results = [
        SearchResult(title="First", url="https://example.com/first", snippet="", engine="test", position=1),
        SearchResult(title="Second", url="https://example.com/second", snippet="", engine="test", position=2),
    ]
    result, _, search, scraper, browser, inference, _ = run_graph(search=RecordingSearchAdapter(results=results), inference=planner)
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
    result, _, _, _, _, _, _ = run_graph(search=RecordingSearchAdapter(results=results), inference=planner, query="how many princess cruise ships dock in miami")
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


def test_local_kb_only_path_synthesizes_when_search_returns_nothing():
    hits = [kb_hit(), kb_hit(point_id="kb-point-0002", score=0.8, text="Qdrant stores embeddings.", metadata={"source": "phase2-verification", "topic": "vectors"})]
    vector = RecordingVectorAdapter(hits=hits)
    result, budget, search, scraper, browser, inference, _ = run_graph(search=RecordingSearchAdapter(results=[]), vector=vector)
    assert result["status"] == "ok"
    assert result["synthesis"] == "Grounded smoke synthesis."
    assert result["rag_status"] == "ok"
    assert len(result["rag_hits"]) == 2
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "evaluate_node", "synthesize_node", "success_node"]
    assert scraper.requests == browser.requests == []
    search_error = [error for error in result["errors"] if error["node"] == "search_node"]
    assert len(search_error) == 1
    assert search_error[0]["recoverable"] is True
    assert "continuing with 2 local knowledge base hits" in search_error[0]["message"]
    synthesis_request = inference.requests[-1]
    assert "---BEGIN LOCAL KNOWLEDGE BASE---" in synthesis_request.messages[1].content
    assert "[KB 1]" in synthesis_request.messages[1].content
    assert "point_id=kb-point-0001" in synthesis_request.messages[1].content
    assert "topic=checkpointing" in synthesis_request.messages[1].content
    assert "---BEGIN EXTRACTED SOURCES---" not in synthesis_request.messages[1].content
    assert len(vector.requests) == 1
    assert vector.requests[0].limit == 5
    assert vector.requests[0].score_threshold == 0.45
    assert vector.requests[0].query == "test query"


def test_hybrid_path_merges_web_and_kb_evidence_in_synthesis_prompt():
    vector = RecordingVectorAdapter(hits=[kb_hit()])
    result, _, _, _, _, inference, _ = run_graph(vector=vector)
    assert result["status"] == "ok"
    assert result["rag_status"] == "ok"
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "extract_node", "evaluate_node", "synthesize_node", "success_node"]
    synthesis_request = inference.requests[-1]
    assert "---BEGIN EXTRACTED SOURCES---" in synthesis_request.messages[1].content
    assert "---BEGIN LOCAL KNOWLEDGE BASE---" in synthesis_request.messages[1].content
    assert "Cite factual web claims with [Source N] and local knowledge" in synthesis_request.messages[0].content
    assert "explicitly flag which parts of the answer are not covered" in synthesis_request.messages[0].content
    assert "knowledge base evidence is authoritative" in synthesis_request.messages[0].content


def test_vector_adapter_failure_is_recoverable_and_web_path_completes():
    result, _, _, _, _, inference, _ = run_graph(vector=RecordingVectorAdapter(error="qdrant unavailable"))
    assert result["status"] == "ok"
    assert result["synthesis"] == "Grounded smoke synthesis."
    assert result["rag_status"] == "unavailable"
    assert result["rag_hits"] == []
    retrieve_errors = [error for error in result["errors"] if error["node"] == "retrieve_node"]
    assert len(retrieve_errors) == 1
    assert retrieve_errors[0]["recoverable"] is True
    synthesis_request = inference.requests[-1]
    assert "---BEGIN LOCAL KNOWLEDGE BASE---" not in synthesis_request.messages[1].content


def test_total_dead_end_without_web_or_kb_evidence_remains_terminal_error():
    result, _, search, scraper, browser, inference, _ = run_graph(search=RecordingSearchAdapter(results=[]))
    assert result["status"] == "error"
    assert result["rag_status"] == "empty"
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "evaluate_node", "error_node"]
    search_error = [error for error in result["errors"] if error["node"] == "search_node"]
    assert len(search_error) == 1
    assert search_error[0]["recoverable"] is False


def test_extraction_failure_falls_back_to_kb_evidence():
    vector = RecordingVectorAdapter(hits=[kb_hit()])
    result, _, _, scraper, browser, inference, _ = run_graph(
        scraper=RecordingScraperAdapter(mode="error"),
        browser=RecordingBrowserAdapter(mode="error"),
        vector=vector,
    )
    assert result["status"] == "ok"
    assert result["synthesis"] == "Grounded smoke synthesis."
    assert trace_nodes(result) == ["plan_node", "retrieve_node", "search_node", "extract_node", "evaluate_node", "synthesize_node", "success_node"]
    extract_error = [error for error in result["errors"] if "all selected source extractions failed" in error["message"]]
    assert len(extract_error) == 1
    assert extract_error[0]["recoverable"] is True
    assert "continuing with 1 local knowledge base hits" in extract_error[0]["message"]


def test_structured_output_includes_rag_fields():
    hits = [kb_hit(text="x" * 3000)]
    result, budget, *_ = run_graph(vector=RecordingVectorAdapter(hits=hits))
    output = smoke_output_from_state(result, budget, "thread-test-0001")
    payload = output.model_dump(mode="json")
    assert payload["rag_status"] == "ok"
    assert payload["rag_hit_count"] == 1
    assert payload["rag_hits"][0]["id"] == "kb-point-0001"
    assert payload["rag_hits"][0]["score"] == 0.9
    assert len(payload["rag_hits"][0]["text"]) == 2048
    assert payload["rag_hits"][0]["metadata"]["topic"] == "checkpointing"


def test_empty_kb_result_produces_no_errors_and_web_path_unchanged():
    result, _, _, _, _, _, vector = run_graph()
    assert result["status"] == "ok"
    assert result["errors"] == []
    assert result["rag_status"] == "empty"
    assert result["rag_hits"] == []
    assert len(vector.requests) == 1
    assert vector.requests[0].correlation_id == CID
INSUFFICIENT_THEN_FOLLOWUP = '{"sufficient": false, "missing": "no passenger figures for either port", "followup_queries": ["PortMiami FY2026 passenger total", "Port Everglades FY2026 passenger total"]}'
SUFFICIENT = '{"sufficient": true, "missing": "", "followup_queries": []}'


def test_loop_reformulates_and_searches_again_when_evidence_insufficient():
    inference = RecordingInferenceAdapter(evaluate_content=[INSUFFICIENT_THEN_FOLLOWUP, SUFFICIENT])
    result, budget, search, scraper, browser, inference, _ = run_graph(inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 1
    assert [entry["outcome"] for entry in result["evaluations"]] == ["loop", "exit_sufficient"]
    assert result["evaluations"][0]["sufficient"] is False
    assert result["evaluations"][0]["followup_queries"] == ["PortMiami FY2026 passenger total", "Port Everglades FY2026 passenger total"]
    searched = [request.query for request in search.requests]
    assert searched[:1] == ["test query"]
    assert "PortMiami FY2026 passenger total" in searched[1:]
    assert "Port Everglades FY2026 passenger total" in searched[1:]
    assert "test query" in result["tried_queries"]
    assert "PortMiami FY2026 passenger total" in result["tried_queries"]
    assert trace_nodes(result).count("search_node") == 2
    assert trace_nodes(result).count("evaluate_node") == 2
    assert result["synthesis"] == "Grounded smoke synthesis."


def test_loop_triggers_on_zero_search_results_and_recovers_with_followup_results():
    followup_results = {
        "alternate phrasing lookup": [SearchResult(title="Recovered", url="https://example.com/recovered", snippet="", engine="test", position=1)],
    }
    search = RecordingSearchAdapter(results=[], results_by_query=followup_results)
    evaluate = '{"sufficient": false, "missing": "no evidence at all", "followup_queries": ["alternate phrasing lookup"]}'
    inference = RecordingInferenceAdapter(evaluate_content=[evaluate, SUFFICIENT])
    result, _, search, scraper, _, _, _ = run_graph(search=search, inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 1
    assert str(result["selected_url"]) == "https://example.com/recovered"
    assert result["synthesis"] == "Grounded smoke synthesis."


def test_loop_stops_at_max_loops_even_when_evidence_stays_insufficient():
    first_gap = '{"sufficient": false, "missing": "no figures", "followup_queries": ["first alternate angle"]}'
    second_gap = '{"sufficient": false, "missing": "still no figures", "followup_queries": ["second alternate angle"]}'
    inference = RecordingInferenceAdapter(evaluate_content=[first_gap, second_gap])
    result, _, search, *_ = run_graph(inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 2
    outcomes = [entry["outcome"] for entry in result["evaluations"]]
    assert outcomes == ["loop", "loop", "exit_max_loops"]
    searched = [request.query for request in search.requests]
    assert "first alternate angle" in searched
    assert "second alternate angle" in searched


def test_loop_exits_when_no_novel_followup_queries():
    duplicate = '{"sufficient": false, "missing": "still thin", "followup_queries": ["test query"]}'
    inference = RecordingInferenceAdapter(evaluate_content=duplicate)
    result, _, search, *_ = run_graph(inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 0
    assert [entry["outcome"] for entry in result["evaluations"]] == ["exit_novel"]
    assert len(search.requests) == 1


def test_loop_exits_cleanly_when_evaluation_unparseable():
    inference = RecordingInferenceAdapter(evaluate_content="I cannot produce evaluation JSON")
    result, *_ = run_graph(inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 0
    assert [entry["outcome"] for entry in result["evaluations"]] == ["exit_parse"]
    assert any(error["node"] == "evaluate_node" and error["recoverable"] for error in result["errors"])


def test_loop_exits_when_budget_remaining_too_small():
    search = RecordingSearchAdapter()
    scraper = RecordingScraperAdapter()
    browser = RecordingBrowserAdapter()
    inference = RecordingInferenceAdapter(evaluate_content=INSUFFICIENT_THEN_FOLLOWUP)
    vector = RecordingVectorAdapter()
    budget = ExecutionBudget(max_steps=6, wall_clock_timeout_ms=30000, crawl_cap=5)
    graph = build_smoke_graph(budget=budget, search_adapter=search, scraper_adapter=scraper, browser_adapter=browser, inference_adapter=inference, vector_adapter=vector)
    result = asyncio.run(graph.ainvoke(initial_state(max_loops=2)))
    assert result["status"] == "ok"
    assert result["loop_count"] == 0
    assert [entry["outcome"] for entry in result["evaluations"]] == ["exit_budget"]


def test_zero_max_loops_skips_evaluation_inference_call():
    inference = RecordingInferenceAdapter(evaluate_content=INSUFFICIENT_THEN_FOLLOWUP)
    result, *_ = run_graph(inference=inference, max_loops=0)
    assert result["status"] == "ok"
    assert inference.evaluate_calls == 0
    assert [entry["outcome"] for entry in result["evaluations"]] == ["exit_max_loops"]


def test_second_iteration_excludes_already_extracted_urls():
    first = [SearchResult(title="First", url="https://example.com/first", snippet="", engine="test", position=1)]
    second_round = [
        SearchResult(title="First again", url="https://example.com/first", snippet="", engine="test", position=1),
        SearchResult(title="Fresh", url="https://example.com/fresh", snippet="", engine="test", position=2),
    ]
    results_by_query = {
        "test query": first,
        "followup lookup": second_round,
    }
    search = RecordingSearchAdapter(results=[], results_by_query=results_by_query)
    evaluate = '{"sufficient": false, "missing": "thin", "followup_queries": ["followup lookup"]}'
    inference = RecordingInferenceAdapter(evaluate_content=[evaluate, SUFFICIENT])
    result, *_ = run_graph(search=search, inference=inference, max_loops=2)
    assert result["status"] == "ok"
    urls = [str(document["url"]) for document in result["source_documents"]]
    assert urls.count("https://example.com/first") == 1
    assert "https://example.com/fresh" in urls
    assert [document["index"] for document in result["source_documents"]] == list(range(1, len(result["source_documents"]) + 1))


def test_failed_extraction_urls_are_not_reselected_on_loop():
    results_by_query = {
        "test query": [SearchResult(title="Broken", url="https://example.com/broken", snippet="", engine="test", position=1)],
        "followup lookup": [
            SearchResult(title="Broken again", url="https://example.com/broken", snippet="", engine="test", position=1),
            SearchResult(title="Fresh", url="https://example.com/fresh", snippet="", engine="test", position=2),
        ],
    }
    search = RecordingSearchAdapter(results=[], results_by_query=results_by_query)
    evaluate = '{"sufficient": false, "missing": "nothing extracted", "followup_queries": ["followup lookup"]}'
    inference = RecordingInferenceAdapter(evaluate_content=[evaluate, SUFFICIENT])
    scraper = RecordingScraperAdapter(mode="error")
    result, _, _, scraper, *_ = run_graph(
        search=search,
        scraper=scraper,
        browser=RecordingBrowserAdapter(mode="error"),
        inference=inference,
        max_loops=2,
    )
    assert "https://example.com/broken" in result["failed_urls"]
    assert result["loop_count"] == 1
    broken_scrape_attempts = [request for request in scraper.requests if str(request.url) == "https://example.com/broken"]
    assert len(broken_scrape_attempts) == 1


def test_evaluations_and_loop_count_surface_in_structured_output():
    inference = RecordingInferenceAdapter(evaluate_content=[INSUFFICIENT_THEN_FOLLOWUP, SUFFICIENT])
    result, budget, *_ = run_graph(inference=inference, max_loops=2)
    output = smoke_output_from_state(result, budget, "thread-test-0001")
    payload = output.model_dump(mode="json")
    assert payload["loop_count"] == 1
    assert len(payload["evaluations"]) == 2
    assert payload["evaluations"][0]["outcome"] == "loop"
    assert payload["evaluations"][0]["missing"] == "no passenger figures for either port"
    assert payload["evaluations"][1]["outcome"] == "exit_sufficient"


def test_budget_exhaustion_flag_prevents_stale_loop_outcome_from_cycling():
    """Regression: when budget exhaustion interrupts the loop, the evaluate node
    fails before recording a fresh evaluation — the routing function must honor
    the exhaustion flag rather than the stale 'loop' outcome, or the graph cycles."""
    from harness.agents.smoke_graph import _route_after_evaluate

    state = {
        "budget_exhausted": True,
        "evaluations": [{"loop": 0, "sufficient": False, "missing": "thin", "followup_queries": ["retry"], "outcome": "loop"}],
        "extracted_content": "some evidence",
        "rag_hits": [],
    }
    assert _route_after_evaluate(state) == "synthesize_node"
    state_without_evidence = {**state, "extracted_content": None}
    assert _route_after_evaluate(state_without_evidence) == "error_node"
    state_not_exhausted = {**state, "budget_exhausted": False}
    assert _route_after_evaluate(state_not_exhausted) == "search_node"


class SlowSecondPassSearchAdapter(RecordingSearchAdapter):
    """Sleeps inside the second-pass search call so wall-clock expiry lands mid-loop."""

    def __init__(self, delay_s=3.5, **kwargs):
        super().__init__(**kwargs)
        self.delay_s = delay_s

    async def search(self, request):
        if len(self.requests) >= 1:
            await asyncio.sleep(self.delay_s)
        return await super().search(request)


def test_wall_clock_exhaustion_mid_loop_terminates_at_terminal_node():
    """Wall-clock expiry inside a loop iteration must reach a terminal node
    rather than cycling on the stale loop outcome."""
    budget = ExecutionBudget(max_steps=60, wall_clock_timeout_ms=3000, crawl_cap=5)
    inference = RecordingInferenceAdapter(evaluate_content=INSUFFICIENT_THEN_FOLLOWUP)
    graph = build_smoke_graph(
        budget=budget,
        search_adapter=SlowSecondPassSearchAdapter(),
        scraper_adapter=RecordingScraperAdapter(),
        browser_adapter=RecordingBrowserAdapter(),
        inference_adapter=inference,
        vector_adapter=RecordingVectorAdapter(),
    )
    result = asyncio.run(graph.ainvoke(initial_state(max_loops=4)))
    assert result["status"] in {"ok", "error"}
    assert trace_nodes(result)[-1] in {"error_node", "success_node"}
    assert result.get("budget_exhausted") is True
    assert any("budget exhausted" in error["message"] for error in result["errors"])



def test_sufficient_verdict_overridden_when_entity_coverage_missing():
    """The evaluator rubber-stamping evidence while its own per-entity coverage
    shows a gap is exactly the production failure mode (HAL fleet count missing
    yet judged sufficient). The deterministic guard must downgrade to a loop and
    synthesize entity-targeted fallback follow-ups."""
    rubberstamp = (
        '{"entities": ["royal caribbean", "holland america"], '
        '"entity_coverage": {"royal caribbean": "covered", "holland america": "missing"}, '
        '"sufficient": true, "missing": "", "followup_queries": []}'
    )
    inference = RecordingInferenceAdapter(evaluate_content=[rubberstamp, SUFFICIENT])
    result, _, search, *_ = run_graph(inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 1
    outcomes = [entry["outcome"] for entry in result["evaluations"]]
    assert outcomes == ["loop", "exit_sufficient"]
    first = result["evaluations"][0]
    assert first["sufficient"] is False
    assert "holland america" in first["missing"]
    assert any("holland america" in query for query in first["followup_queries"])
    searched = [request.query for request in search.requests]
    assert any("holland america" in query for query in searched[1:])


def test_sufficient_verdict_overridden_when_first_pass_evidence_below_floor():
    """A first-pass sufficient verdict with fewer evidence items than the floor
    cannot be trusted even when every entity is nominally covered; the guard
    forces exactly one extra iteration (the floor is first-pass only)."""
    covered = (
        '{"entities": ["qdrant"], "entity_coverage": {"qdrant": "covered"}, '
        '"sufficient": true, "missing": "", "followup_queries": []}'
    )
    inference = RecordingInferenceAdapter(evaluate_content=[covered, SUFFICIENT])
    result, _, search, *_ = run_graph(inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 1
    outcomes = [entry["outcome"] for entry in result["evaluations"]]
    assert outcomes == ["loop", "exit_sufficient"]
    first = result["evaluations"][0]
    assert first["sufficient"] is False
    assert "floor" in first["missing"]
    assert any("qdrant" in query for query in first["followup_queries"])


def test_sufficient_verdict_accepted_when_floor_met_and_entities_covered():
    """With three or more evidence items and all entities covered, a first-pass
    sufficient verdict stands — the guards must not force pointless loops."""
    results = [
        SearchResult(title=f"Source {index}", url=f"https://example.com/source-{index}", snippet="", engine="test", position=index)
        for index in range(1, 4)
    ]
    search = RecordingSearchAdapter(results=results)
    solid = (
        '{"entities": ["qdrant"], "entity_coverage": {"qdrant": "covered"}, '
        '"sufficient": true, "missing": "", "followup_queries": []}'
    )
    inference = RecordingInferenceAdapter(evaluate_content=solid)
    result, *_ = run_graph(search=search, inference=inference, max_loops=2)
    assert result["status"] == "ok"
    assert result["loop_count"] == 0
    assert [entry["outcome"] for entry in result["evaluations"]] == ["exit_sufficient"]
    assert len(search.requests) == 1
