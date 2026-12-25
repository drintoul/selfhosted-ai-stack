import asyncio

import pytest
from pydantic import ValidationError

from harness.adapters.browser import BrowserAdapter
from harness.adapters.inference import InferenceAdapter
from harness.adapters.scraper import ScraperAdapter
from harness.adapters.search import SearchAdapter
from harness.contracts.v1.browser import BrowserRenderRequest, BrowserRenderResponse
from harness.contracts.v1.inference import (
    EmbeddingRequest,
    EmbeddingResponse,
    InferenceMessage,
    InferenceRequest,
    InferenceResponse,
    ModelRole,
)
from harness.contracts.v1.scraper import CrawlRequest, CrawlResponse, JavaScriptEscalation, ScrapeResponse
from harness.contracts.v1.search import SearchRequest, SearchResponse, SearchResult


def test_model_roles_are_exact():
    assert {role.value for role in ModelRole} == {"router", "synthesizer", "embeddings"}


def test_inference_contract_accepts_router_role():
    request = InferenceRequest(
        role=ModelRole.ROUTER,
        messages=[InferenceMessage(role="user", content="route this")],
        max_tokens=128,
        temperature=0,
    )
    assert request.contract_version == "v1"


def test_chat_contract_rejects_embeddings_role():
    with pytest.raises(ValidationError):
        InferenceRequest(
            role=ModelRole.EMBEDDINGS,
            messages=[InferenceMessage(role="user", content="embed this")],
            max_tokens=128,
            temperature=0,
        )


def test_contracts_reject_extra_fields():
    with pytest.raises(ValidationError):
        SearchRequest(query="test", max_results=3, unexpected=True)


def test_embedding_response_requires_consistent_dimensions():
    with pytest.raises(ValidationError, match="consistent dimensions"):
        EmbeddingResponse(model="embed-model", embeddings=[[1.0], [1.0, 2.0]])


def test_scraper_requires_structured_escalation_when_js_is_required():
    with pytest.raises(ValidationError, match="javascript_escalation"):
        ScrapeResponse(url="https://example.com", status_code=200, requires_js=True)


def test_scraper_escalation_must_not_exist_when_js_is_not_required():
    with pytest.raises(ValidationError, match="must be absent"):
        ScrapeResponse(
            url="https://example.com",
            status_code=200,
            requires_js=False,
            javascript_escalation=JavaScriptEscalation(
                reason="empty_static_content",
                recommended_action="playwright_render",
                confidence="medium",
            ),
        )


def test_crawl_requires_js_must_reflect_pages():
    page = ScrapeResponse(
        url="https://example.com",
        status_code=200,
        requires_js=True,
        javascript_escalation=JavaScriptEscalation(
            reason="empty_static_content",
            recommended_action="playwright_render",
            confidence="medium",
        ),
    )
    with pytest.raises(ValidationError, match="requires_js must reflect"):
        CrawlResponse(start_url="https://example.com", pages=[page], completed=True, requires_js=False)


class FakeInferenceAdapter(InferenceAdapter):
    async def generate(self, request: InferenceRequest) -> InferenceResponse:
        return InferenceResponse(
            role=request.role,
            model="test-model",
            content="ok",
            prompt_tokens=1,
            completion_tokens=1,
        )

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        return EmbeddingResponse(model="test-embedding-model", embeddings=[[0.0] for _ in request.inputs])


class FakeSearchAdapter(SearchAdapter):
    async def search(self, request: SearchRequest) -> SearchResponse:
        return SearchResponse(
            provider="test-search",
            results=[
                SearchResult(title="Example", url="https://example.com", snippet="example", engine="test-engine", position=1)
            ],
            took_ms=1,
        )


class FakeBrowserAdapter(BrowserAdapter):
    async def render(self, request: BrowserRenderRequest) -> BrowserRenderResponse:
        return BrowserRenderResponse(
            url=request.url,
            status_code=200,
            title="Rendered",
            html="<html></html>",
            text="text",
        )


class FakeScraperAdapter(ScraperAdapter):
    async def scrape(self, request):
        return ScrapeResponse(url=request.url, status_code=200, requires_js=False)

    async def crawl(self, request: CrawlRequest) -> CrawlResponse:
        page = ScrapeResponse(url=request.start_url, status_code=200, requires_js=False)
        return CrawlResponse(start_url=request.start_url, pages=[page], completed=True, requires_js=False)


def test_adapter_contract_versions_and_async_contracts():
    inference = FakeInferenceAdapter()
    search = FakeSearchAdapter()
    scraper = FakeScraperAdapter()
    browser = FakeBrowserAdapter()
    assert inference.contract_version == "v1"
    assert search.contract_version == "v1"
    assert scraper.contract_version == "v1"
    assert browser.contract_version == "v1"

    inference_response = asyncio.run(
        inference.generate(
            InferenceRequest(
                role=ModelRole.SYNTHESIZER,
                messages=[InferenceMessage(role="user", content="write")],
                max_tokens=10,
                temperature=0,
            )
        )
    )
    assert inference_response.content == "ok"

    search_response = asyncio.run(search.search(SearchRequest(query="example", max_results=1)))
    assert len(search_response.results) == 1

    browser_response = asyncio.run(
        browser.render(BrowserRenderRequest(url="https://example.com", timeout_ms=1000, wait_after_load_ms=0))
    )
    assert browser_response.status_code == 200


def test_abstract_adapters_cannot_be_instantiated():
    with pytest.raises(TypeError):
        InferenceAdapter()
    with pytest.raises(TypeError):
        SearchAdapter()
    with pytest.raises(TypeError):
        ScraperAdapter()
    with pytest.raises(TypeError):
        BrowserAdapter()
