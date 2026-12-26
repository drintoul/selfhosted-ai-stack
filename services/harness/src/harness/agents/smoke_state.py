from typing import Literal, Required, TypedDict

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field

from harness.contracts.v1.search import SearchResult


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


class SmokeGraphState(TypedDict, total=False):
    query: Required[str]
    correlation_id: Required[str]
    search_results: list[SearchResult]
    selected_url: AnyHttpUrl | None
    extracted_content: str | None
    source_adapter: Literal["scrape", "browser"] | None
    synthesis: str | None
    errors: list[SmokeError]
    step_trace: list[SmokeStepTrace]
    status: Literal["ok", "error"] | None


class SmokeRunOutput(ContractModel):
    status: Literal["ok", "error"]
    query: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=1, max_length=128)
    selected_url: AnyHttpUrl | None
    source_adapter: Literal["scrape", "browser"] | None
    synthesis: str | None = Field(default=None, max_length=65536)
    errors: list[SmokeError] = Field(default_factory=list, max_length=128)
    step_trace: list[SmokeStepTrace] = Field(default_factory=list, max_length=128)
    steps_used: int = Field(ge=0)
    search_result_count: int = Field(ge=0)
    extracted_content_chars: int = Field(ge=0)
    extracted_content_preview: str = Field(default="", max_length=1024)
