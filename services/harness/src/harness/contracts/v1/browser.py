from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BrowserRenderRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    url: AnyHttpUrl
    timeout_ms: int = Field(gt=0, le=120000)
    wait_after_load_ms: int = Field(ge=0, le=30000)
    check_selector: str | None = Field(default=None, min_length=1, max_length=512)
    correlation_id: str | None = Field(default=None, max_length=128)


class BrowserRenderResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    url: AnyHttpUrl
    status_code: int = Field(ge=100, le=599)
    title: str | None = Field(default=None, max_length=512)
    html: str
    text: str
    metadata: dict[str, str] = Field(default_factory=dict, max_length=128)
    correlation_id: str | None = Field(default=None, max_length=128)
