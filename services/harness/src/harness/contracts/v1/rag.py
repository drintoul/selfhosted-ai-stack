import re
from typing import Any, Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator, model_validator

_SAFE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$"
_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_METADATA_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
RESERVED_METADATA_KEYS = {
    "text",
    "source_url",
    "source_type",
    "source_adapter",
    "content_hash",
    "thread_id",
    "correlation_id",
    "ingested_at",
    "chunk_index",
    "chunk_count",
}


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


SafeOptionalId = str | None


class RagIngestRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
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
            if key in RESERVED_METADATA_KEYS:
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
    content_hash: str = Field(pattern=_SHA256_PATTERN)
    input_chunk_count: int = Field(ge=1, le=128)
    upserted_count: int = Field(ge=0, le=128)
    deduplicated_count: int = Field(ge=0, le=128)
    overwritten_count: int = Field(ge=0, le=128)
    point_ids: list[str] = Field(min_length=1, max_length=128)
    ingested_at: str = Field(min_length=20, max_length=64)


class RagQueryRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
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
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=64)


class RagQueryResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str = Field(min_length=1, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    hits: list[RagSearchHit] = Field(max_length=50)


class RagDeleteRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    content_hash: str | None = Field(default=None, pattern=_SHA256_PATTERN)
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

class RagAnswerRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    query: str = Field(min_length=1, max_length=8192)
    limit: int = Field(default=5, ge=1, le=20)
    score_threshold: float | None = Field(default=None, ge=0, le=1)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID_PATTERN)


class RagAnswerResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    collection: str
    correlation_id: str
    answer: str
    hits: list[RagSearchHit]
    model: str | None = None
