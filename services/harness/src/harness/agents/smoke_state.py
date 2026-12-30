from typing import Any, Literal, Required, TypedDict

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


class SmokeInvokeRequest(ContractModel):
    query: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")


class SmokeGraphState(TypedDict, total=False):
    """Serializable smoke graph state.

    Nested values are plain JSON-compatible dictionaries/strings rather than
    project-specific Pydantic objects. This allows the PostgreSQL checkpointer
    to use strict msgpack deserialization without reconstructing arbitrary
    project classes.
    """

    query: Required[str]
    correlation_id: Required[str]
    research_queries: list[str]
    planner_status: str | None
    search_results: list[dict[str, Any]]
    selected_url: str | None
    selected_urls: list[str]
    selected_sources: list[dict[str, Any]]
    extracted_content: str | None
    source_adapter: Literal["scrape", "browser"] | None
    source_documents: list[dict[str, Any]]
    rag_hits: list[dict[str, Any]]
    rag_status: str | None
    synthesis: str | None
    errors: list[dict[str, Any]]
    step_trace: list[dict[str, Any]]
    status: Literal["ok", "error"] | None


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
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=64)


class SmokeRunOutput(ContractModel):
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
