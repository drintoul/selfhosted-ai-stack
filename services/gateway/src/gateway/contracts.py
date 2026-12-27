from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field

_SAFE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$"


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


class RunResponse(ContractModel):
    status: Literal["ok", "error"]
    query: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=128)
    selected_url: AnyHttpUrl | None
    source_adapter: Literal["scrape", "browser"] | None
    synthesis: str | None = Field(default=None, max_length=65536)
    errors: list[RunError] = Field(default_factory=list, max_length=128)
    step_trace: list[RunStepTrace] = Field(default_factory=list, max_length=128)
    steps_used: int = Field(ge=0)
    search_result_count: int = Field(ge=0)
    extracted_content_chars: int = Field(ge=0)
    extracted_content_preview: str = Field(default="", max_length=1024)
