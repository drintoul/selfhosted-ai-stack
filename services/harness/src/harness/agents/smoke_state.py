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
    search_results: list[dict[str, Any]]
    selected_url: str | None
    extracted_content: str | None
    source_adapter: Literal["scrape", "browser"] | None
    synthesis: str | None
    errors: list[dict[str, Any]]
    step_trace: list[dict[str, Any]]
    status: Literal["ok", "error"] | None


class SmokeRunOutput(ContractModel):
    status: Literal["ok", "error"]
    query: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    selected_url: AnyHttpUrl | None
    source_adapter: Literal["scrape", "browser"] | None
    synthesis: str | None = Field(default=None, max_length=65536)
    errors: list[SmokeError] = Field(default_factory=list, max_length=128)
    step_trace: list[SmokeStepTrace] = Field(default_factory=list, max_length=128)
    steps_used: int = Field(ge=0)
    search_result_count: int = Field(ge=0)
    extracted_content_chars: int = Field(ge=0)
    extracted_content_preview: str = Field(default="", max_length=1024)
