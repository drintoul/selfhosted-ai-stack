import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
_SAFE_RUN_ID = re.compile(r"^[0-9a-fA-F-]{32,36}$")


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RunRequest(ContractModel):
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    query: str = Field(min_length=1, max_length=512)
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID.pattern)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID.pattern)


class RunSubmitOptions(ContractModel):
    max_loops: int | None = Field(default=None, ge=0, le=4)
    max_steps: int | None = Field(default=None, ge=4, le=64)
    wall_clock_timeout_ms: int | None = Field(default=None, ge=10000, le=3600000)


class RunSubmitRequest(RunRequest):
    options: RunSubmitOptions | None = None


class RagIngestRequest(ContractModel):
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    text: str | None = Field(default=None, min_length=1, max_length=200000)
    source_url: str | None = Field(default=None, min_length=8, max_length=2048)
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID.pattern)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID.pattern)
    metadata: dict[str, str | int | float | bool] | None = None

    @model_validator(mode="after")
    def exactly_one_source(self):
        if (self.text is None) == (self.source_url is None):
            raise ValueError("exactly one of text or source_url is required")
        return self


class RagQueryRequest(ContractModel):
    collection: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]{0,127}$")
    query: str = Field(min_length=1, max_length=512)
    limit: int = Field(default=5, ge=1, le=20)
    score_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    correlation_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=_SAFE_ID.pattern)


def safe_thread_id(value: str) -> bool:
    return bool(_SAFE_ID.fullmatch(value))


def safe_run_id(value: str) -> bool:
    return bool(_SAFE_RUN_ID.fullmatch(value))
