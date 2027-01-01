from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class VectorDocument(ContractModel):
    contract_version: Literal["v1"] = "v1"
    id: UUID | None = None
    text: str = Field(min_length=1, max_length=16384)
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=64)


class VectorUpsertRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    documents: list[VectorDocument] = Field(min_length=1, max_length=128)
    correlation_id: str | None = Field(default=None, max_length=128)


class VectorUpsertResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str = Field(min_length=1, max_length=128)
    upserted_count: int = Field(ge=0)
    ids: list[str] = Field(min_length=1, max_length=128)
    correlation_id: str | None = Field(default=None, max_length=128)


class VectorSearchRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    query: str = Field(min_length=1, max_length=8192)
    limit: int = Field(ge=1, le=50)
    score_threshold: float | None = Field(default=None, ge=0, le=1)
    correlation_id: str | None = Field(default=None, max_length=128)


class VectorSearchHit(ContractModel):
    contract_version: Literal["v1"] = "v1"
    id: str = Field(min_length=1, max_length=128)
    score: float
    text: str = Field(default="", max_length=16384)
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=64)


class VectorSearchResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str = Field(min_length=1, max_length=128)
    hits: list[VectorSearchHit] = Field(max_length=50)
    embedding_load_duration_ms: int | None = Field(default=None, ge=0)
    correlation_id: str | None = Field(default=None, max_length=128)


class VectorCollectionStatus(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str = Field(min_length=1, max_length=128)
    exists: bool
    points_count: int | None = Field(default=None, ge=0)
    vector_size: int | None = Field(default=None, gt=0)
    distance: str | None = Field(default=None, max_length=32)
    correlation_id: str | None = Field(default=None, max_length=128)


class VectorDeleteRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    selector: dict[str, str] = Field(min_length=1, max_length=8)
    correlation_id: str | None = Field(default=None, max_length=128)


class VectorDeleteResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    collection: str = Field(min_length=1, max_length=128)
    status: Literal["completed"]
    correlation_id: str | None = Field(default=None, max_length=128)
