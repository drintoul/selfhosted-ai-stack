from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AuditEvent(ContractModel):
    contract_version: Literal["v1"] = "v1"
    id: str = Field(min_length=1, max_length=64)
    event_type: str = Field(min_length=1, max_length=64)
    correlation_id: str = Field(min_length=1, max_length=128)
    thread_id: str | None = Field(default=None, max_length=128)
    status: str = Field(min_length=1, max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=64)
    created_at: datetime


class AuditEventsResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    status: Literal["ok"]
    correlation_id: str = Field(min_length=1, max_length=128)
    events: list[AuditEvent] = Field(max_length=100)
