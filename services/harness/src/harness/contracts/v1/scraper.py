from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


ScrapeFormat = Literal["markdown", "html", "raw_html", "links"]


class JavaScriptEscalation(ContractModel):
    contract_version: Literal["v1"] = "v1"
    reason: str = Field(min_length=1, max_length=256)
    recommended_action: Literal["playwright_render"]
    confidence: Literal["low", "medium", "high"]


class ScrapeRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    url: AnyHttpUrl
    formats: list[ScrapeFormat] = Field(min_length=1, max_length=4)
    timeout_ms: int = Field(gt=0, le=120000)
    correlation_id: str | None = Field(default=None, max_length=128)


class ScrapeResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    url: AnyHttpUrl
    status_code: int = Field(ge=100, le=599)
    title: str | None = Field(default=None, max_length=512)
    markdown: str | None = None
    html: str | None = None
    links: list[AnyHttpUrl] = Field(default_factory=list, max_length=1000)
    metadata: dict[str, str] = Field(default_factory=dict, max_length=128)
    requires_js: bool
    javascript_escalation: JavaScriptEscalation | None = None
    correlation_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def escalation_matches_requires_js(self):
        if self.requires_js and self.javascript_escalation is None:
            raise ValueError("javascript_escalation is required when requires_js is true")
        if not self.requires_js and self.javascript_escalation is not None:
            raise ValueError("javascript_escalation must be absent when requires_js is false")
        return self


class CrawlRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    start_url: AnyHttpUrl
    max_pages: int = Field(gt=0, le=1000)
    formats: list[ScrapeFormat] = Field(min_length=1, max_length=4)
    timeout_ms: int = Field(gt=0, le=300000)
    correlation_id: str | None = Field(default=None, max_length=128)


class CrawlResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    start_url: AnyHttpUrl
    pages: list[ScrapeResponse] = Field(max_length=1000)
    completed: bool
    requires_js: bool
    correlation_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def requires_js_matches_pages(self):
        if self.requires_js != any(page.requires_js for page in self.pages):
            raise ValueError("requires_js must reflect whether any page requires JavaScript")
        return self
