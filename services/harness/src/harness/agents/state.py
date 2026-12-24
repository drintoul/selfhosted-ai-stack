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


class AgentInvokeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    correlation_id: str
    steps_used: int
    output: str
    tools_used: list[str]
