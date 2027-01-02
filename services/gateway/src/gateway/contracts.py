import re
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator, model_validator

_SAFE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$"
_METADATA_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_RESERVED_METADATA_KEYS = {"text", "source_url", "source_type", "source_adapter", "content_hash", "thread_id", "correlation_id", "ingested_at", "chunk_index", "chunk_count"}


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunRequest(ContractModel):
    query: str = Field(min_length=1, max_length=512)
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)


class RunError(ContractModel):
    node: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2048)
    recoverable: bool


class RunStepTrace(ContractModel):
    node: str = Field(min_length=1, max_length=128)
    status: Literal["completed", "failed"]
    detail: str = Field(default="", max_length=1024)


class RunSourceDocument(ContractModel):
    index: int = Field(ge=1, le=15)
    url: AnyHttpUrl
    title: str = Field(default="", max_length=512)
    research_query: str = Field(default="", max_length=512)
    adapter: Literal["scrape", "browser"]
    chars: int = Field(ge=0, le=12000)


class RunRagHit(ContractModel):
    id: str = Field(min_length=1, max_length=128)
    score: float
    text: str = Field(default="", max_length=2048)
    metadata: dict = Field(default_factory=dict, max_length=64)


class RunEvaluation(ContractModel):
    loop: int = Field(ge=0, le=8)
    sufficient: bool
    missing: str = Field(default="", max_length=512)
    followup_queries: list[str] = Field(default_factory=list, max_length=3)
    outcome: Literal["loop", "exit_sufficient", "exit_novel", "exit_budget", "exit_max_loops", "exit_parse", "exit_adapter"] = Field(max_length=32)


class RunResponse(ContractModel):
    status: Literal["ok", "error"]
    query: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    research_queries: list[str] = Field(default_factory=list, max_length=3)
    planner_status: str | None = Field(default=None, max_length=64)
    selected_url: AnyHttpUrl | None
    selected_urls: list[AnyHttpUrl] = Field(default_factory=list, max_length=3)
    source_documents: list[RunSourceDocument] = Field(default_factory=list, max_length=15)
    source_adapter: Literal["scrape", "browser"] | None
    rag_hits: list[RunRagHit] = Field(default_factory=list, max_length=8)
    rag_status: str | None = Field(default=None, max_length=32)
    rag_hit_count: int = Field(default=0, ge=0)
    synthesis: str | None = Field(default=None, max_length=65536)
    errors: list[RunError] = Field(default_factory=list, max_length=128)
    step_trace: list[RunStepTrace] = Field(default_factory=list, max_length=128)
    loop_count: int = Field(default=0, ge=0, le=8)
    evaluations: list[RunEvaluation] = Field(default_factory=list, max_length=8)
    steps_used: int = Field(ge=0)
    search_result_count: int = Field(ge=0)
    extracted_content_chars: int = Field(ge=0)
    extracted_content_preview: str = Field(default="", max_length=1024)


class RunSubmitOptions(ContractModel):
    max_loops: int | None = Field(default=None, ge=0, le=4)
    max_steps: int | None = Field(default=None, ge=4, le=64)
    wall_clock_timeout_ms: int | None = Field(default=None, ge=10000, le=3600000)


class RunSubmitRequest(ContractModel):
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    query: str = Field(min_length=1, max_length=512)
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    options: RunSubmitOptions | None = None


class RunSubmitResponse(ContractModel):
    status: Literal["running"]
    run_id: str = Field(min_length=8, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)


class RunStatusResponse(ContractModel):
    status: Literal["running", "ok", "error", "interrupted"]
    run_id: str = Field(min_length=8, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    created_at: str = Field(default="", max_length=64)
    started_at: str | None = Field(default=None, max_length=64)
    finished_at: str | None = Field(default=None, max_length=64)
    step_trace: list[RunStepTrace] = Field(default_factory=list, max_length=128)
    result: RunResponse | None = None
    error: str | None = Field(default=None, max_length=1024)


class RagIngestRequest(ContractModel):
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    text: str | None = Field(default=None, min_length=1, max_length=200000)
    source_url: AnyHttpUrl | None = None
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    metadata: dict[str, str] = Field(default_factory=dict, max_length=16)

    @field_validator("metadata")
    @classmethod
    def metadata_must_be_bounded_and_not_spoof_provenance(cls, value: dict[str, str]) -> dict[str, str]:
        for key, item in value.items():
            if not _METADATA_KEY_RE.fullmatch(key):
                raise ValueError("metadata keys must start with a letter and use letters, digits, underscore, dot, or hyphen")
            if key in _RESERVED_METADATA_KEYS:
                raise ValueError(f"metadata key {key!r} is reserved for RAG provenance")
            if len(item) > 512:
                raise ValueError("metadata values must not exceed 512 characters")
        return value

    @model_validator(mode="after")
    def exactly_one_source_is_required(self):
        if (self.text is None) == (self.source_url is None):
            raise ValueError("exactly one of text or source_url is required")
        return self


class RagIngestResponse(ContractModel):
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


class RagQueryRequest(ContractModel):
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    query: str = Field(min_length=1, max_length=8192)
    limit: int = Field(default=5, ge=1, le=50)
    score_threshold: float | None = Field(default=None, ge=0, le=1)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)


class RagSearchHit(ContractModel):
    contract_version: Literal["v1"] = "v1"
    id: str = Field(min_length=1, max_length=128)
    score: float
    text: str = Field(default="", max_length=16384)
    metadata: dict = Field(default_factory=dict, max_length=64)


class RagQueryResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str = Field(min_length=1, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    hits: list[RagSearchHit] = Field(max_length=50)


class RagAnswerRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    query: str = Field(min_length=1, max_length=8192)
    limit: int = Field(default=5, ge=1, le=20)
    score_threshold: float | None = Field(default=None, ge=0, le=1)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128)


class RagAnswerResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str
    correlation_id: str
    answer: str
    hits: list[RagSearchHit] = Field(max_length=50)
    model: str | None = None


class RagDeleteRequest(ContractModel):
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    content_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)
    source_url: AnyHttpUrl | None = None
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)

    @model_validator(mode="after")
    def at_least_one_selector_is_required(self):
        if self.content_hash is None and self.thread_id is None and self.source_url is None:
            raise ValueError("at least one delete selector is required")
        return self


class RagDeleteResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str = Field(min_length=1, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    delete_status: Literal["completed"]


class RagStatusResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str = Field(min_length=1, max_length=128)
    exists: bool
    points_count: int | None = Field(default=None, ge=0)
    vector_size: int | None = Field(default=None, gt=0)
    distance: str | None = Field(default=None, max_length=32)
    correlation_id: str = Field(min_length=1, max_length=128)


class CheckpointAuditResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    thread_id: str = Field(min_length=1, max_length=128)
    checkpoint_count: int = Field(ge=0)
    write_count: int = Field(ge=0)
    blob_count: int = Field(ge=0)
    checkpoint_namespaces: list[str] = Field(default_factory=list, max_length=64)
    latest_checkpoint_id: str | None = Field(default=None, max_length=128)
    channels: list[str] = Field(default_factory=list, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)


class AuditEvent(ContractModel):
    contract_version: Literal["v1"] = "v1"
    id: str = Field(min_length=1, max_length=64)
    event_type: str = Field(min_length=1, max_length=64)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str | None = Field(default=None, max_length=128)
    status: str = Field(min_length=1, max_length=32)
    metadata: dict = Field(default_factory=dict, max_length=64)
    created_at: str = Field(min_length=10, max_length=64)


class AuditEventsResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    correlation_id: str = Field(min_length=1, max_length=128)
    events: list[AuditEvent] = Field(max_length=100)

class RagSourceCreate(ContractModel):
    contract_version: Literal["v1"] = "v1"
    url: str = Field(min_length=12, max_length=2048, pattern=r"^https?://")
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    title: str = Field(default="", max_length=256)
    tags: list[str] = Field(default_factory=list, max_length=16)
    refresh_interval_hours: int | None = Field(default=None, ge=1, le=8760)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128)


class RagSource(ContractModel):
    contract_version: Literal["v1"] = "v1"
    model_config = ConfigDict(extra="allow")

    source_id: str
    url: str
    collection: str
    title: str = ""
    tags: list = Field(default_factory=list)
    refresh_interval_hours: int | None = None
    created_at: str | None = None
    last_ingested_at: str | None = None
    last_ingest_status: str | None = None
    last_ingest_chunks: int | None = None
    last_error: str | None = None


class RagSourceListResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    model_config = ConfigDict(extra="allow")

    sources: list[dict] = Field(max_length=512)


class RagSourceUpdate(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    title: str | None = Field(default=None, max_length=256)
    tags: list[str] | None = None
    refresh_interval_hours: int | None = Field(default=None, ge=1, le=8760)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128)


class RagSourceDeleteResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    deleted: bool
