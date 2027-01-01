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
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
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
    collection: str | None
    research_queries: list[str]
    planner_status: str | None
    max_loops: int
    loop_count: int
    tried_queries: list[str]
    failed_urls: list[str]
    evaluations: list[dict[str, Any]]
    budget_exhausted: bool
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
    index: int = Field(ge=1, le=15)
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


class SmokeEvaluation(ContractModel):
    loop: int = Field(ge=0, le=8)
    sufficient: bool
    missing: str = Field(default="", max_length=512)
    followup_queries: list[str] = Field(default_factory=list, max_length=3)
    outcome: Literal["loop", "exit_sufficient", "exit_novel", "exit_budget", "exit_max_loops", "exit_parse", "exit_adapter"] = Field(max_length=32)


class SmokeRunOutput(ContractModel):
    status: Literal["ok", "error"]
    query: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    research_queries: list[str] = Field(default_factory=list, max_length=3)
    planner_status: str | None = Field(default=None, max_length=64)
    selected_url: AnyHttpUrl | None
    selected_urls: list[AnyHttpUrl] = Field(default_factory=list, max_length=3)
    source_documents: list[SmokeSourceDocument] = Field(default_factory=list, max_length=15)
    source_adapter: Literal["scrape", "browser"] | None
    rag_hits: list[SmokeRagHit] = Field(default_factory=list, max_length=8)
    rag_status: str | None = Field(default=None, max_length=32)
    rag_hit_count: int = Field(default=0, ge=0)
    synthesis: str | None = Field(default=None, max_length=65536)
    errors: list[SmokeError] = Field(default_factory=list, max_length=128)
    step_trace: list[SmokeStepTrace] = Field(default_factory=list, max_length=128)
    loop_count: int = Field(default=0, ge=0, le=8)
    evaluations: list[SmokeEvaluation] = Field(default_factory=list, max_length=8)
    steps_used: int = Field(ge=0)
    search_result_count: int = Field(ge=0)
    extracted_content_chars: int = Field(ge=0)
    extracted_content_preview: str = Field(default="", max_length=1024)


_SAFE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$"


class SmokeRunOptions(ContractModel):
    max_loops: int | None = Field(default=None, ge=0, le=4)
    max_steps: int | None = Field(default=None, ge=4, le=64)
    wall_clock_timeout_ms: int | None = Field(default=None, ge=10000, le=3600000)


class SmokeRunSubmitRequest(ContractModel):
    query: str = Field(min_length=1, max_length=512)
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    correlation_id: str = Field(min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    options: SmokeRunOptions | None = None


class SmokeRunSubmitResponse(ContractModel):
    status: Literal["running"]
    run_id: str = Field(min_length=8, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)


class SmokeRunStatusResponse(ContractModel):
    status: Literal["running", "ok", "error", "interrupted"]
    run_id: str = Field(min_length=8, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    created_at: str = Field(default="", max_length=64)
    started_at: str | None = Field(default=None, max_length=64)
    finished_at: str | None = Field(default=None, max_length=64)
    step_trace: list[SmokeStepTrace] = Field(default_factory=list, max_length=128)
    result: SmokeRunOutput | None = None
    error: str | None = Field(default=None, max_length=1024)
