from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SearchRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    query: str = Field(min_length=1, max_length=512)
    max_results: int = Field(ge=1, le=50)
    safe_search: bool = True
    correlation_id: str | None = Field(default=None, max_length=128)


class SearchResult(ContractModel):
    contract_version: Literal["v1"] = "v1"
    title: str = Field(min_length=1, max_length=512)
    url: AnyHttpUrl
    snippet: str = Field(default="", max_length=4096)
    engine: str = Field(min_length=1, max_length=128)
    position: int = Field(ge=1)


class SearchResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    provider: str = Field(min_length=1, max_length=128)
    results: list[SearchResult] = Field(max_length=50)
    took_ms: int = Field(ge=0)
    correlation_id: str | None = Field(default=None, max_length=128)
