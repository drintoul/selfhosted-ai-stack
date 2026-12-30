from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SmokeError(ContractModel):
    node: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2048)
    recoverable: bool


class SmokeStepTrace(ContractModel):
    node: str = Field(min_length=1, max_length=128)
    status: Literal["completed", "failed"]
    detail: str = Field(default="", max_length=1024)


class SmokeSourceDocument(ContractModel):
    index: int = Field(ge=1, le=3)
    url: AnyHttpUrl
    title: str = Field(default="", max_length=512)
    research_query: str = Field(default="", max_length=512)
    adapter: Literal["scrape", "browser"]
    chars: int = Field(ge=0, le=12000)


class SmokeRagHit(ContractModel):
    id: str = Field(min_length=1, max_length=128)
    score: float
    text: str = Field(default="", max_length=2048)
    metadata: dict = Field(default_factory=dict, max_length=64)


class SmokeRunResult(ContractModel):
    status: Literal["ok", "error"]
    query: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    research_queries: list[str] = Field(default_factory=list, max_length=3)
    planner_status: str | None = Field(default=None, max_length=64)
    selected_url: AnyHttpUrl | None
    selected_urls: list[AnyHttpUrl] = Field(default_factory=list, max_length=3)
    source_documents: list[SmokeSourceDocument] = Field(default_factory=list, max_length=3)
    source_adapter: Literal["scrape", "browser"] | None
    rag_hits: list[SmokeRagHit] = Field(default_factory=list, max_length=8)
    rag_status: str | None = Field(default=None, max_length=32)
    rag_hit_count: int = Field(default=0, ge=0)
    synthesis: str | None = Field(default=None, max_length=65536)
    errors: list[SmokeError] = Field(default_factory=list, max_length=128)
    step_trace: list[SmokeStepTrace] = Field(default_factory=list, max_length=128)
    steps_used: int = Field(ge=0)
    search_result_count: int = Field(ge=0)
    extracted_content_chars: int = Field(ge=0)
    extracted_content_preview: str = Field(default="", max_length=1024)


class RagIngestResult(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str = Field(min_length=1, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    source_type: Literal["text", "url"]
    source_url: AnyHttpUrl | None
    source_adapter: Literal["none", "scrape", "browser"]
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    input_chunk_count: int = Field(ge=1, le=128)
    upserted_count: int = Field(ge=0, le=128)
    deduplicated_count: int = Field(ge=0, le=128)
    overwritten_count: int = Field(ge=0, le=128)
    point_ids: list[str] = Field(min_length=1, max_length=128)
    ingested_at: str = Field(min_length=20, max_length=64)


class RagSearchHit(ContractModel):
    contract_version: Literal["v1"] = "v1"
    id: str = Field(min_length=1, max_length=128)
    score: float
    text: str = Field(default="", max_length=16384)
    metadata: dict = Field(default_factory=dict, max_length=64)


class RagSearchResult(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str = Field(min_length=1, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    hits: list[RagSearchHit] = Field(max_length=50)
