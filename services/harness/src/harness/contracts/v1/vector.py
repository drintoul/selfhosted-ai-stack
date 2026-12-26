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
    correlation_id: str | None = Field(default=None, max_length=128)
