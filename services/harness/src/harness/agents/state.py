from typing import Literal, TypedDict

from langchain_core.messages import BaseMessage
from pydantic import BaseModel, ConfigDict, Field


class HarnessState(TypedDict):
    messages: list[BaseMessage]
    requested_tools: list[str]
    steps_used: int


class AgentInvokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: str = Field(min_length=1, max_length=8192)
    requested_tools: list[str] = Field(default_factory=list, max_length=32)
    thread_id: str | None = Field(default=None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")


class AgentInvokeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    correlation_id: str
    thread_id: str
    steps_used: int
    output: str
    tools_used: list[str]
