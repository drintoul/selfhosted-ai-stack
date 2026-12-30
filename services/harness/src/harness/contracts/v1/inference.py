from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelRole(StrEnum):
    ROUTER = "router"
    SYNTHESIZER = "synthesizer"
    EMBEDDINGS = "embeddings"


class InferenceMessage(ContractModel):
    contract_version: Literal["v1"] = "v1"
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1, max_length=65536)


class InferenceRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    role: ModelRole
    messages: list[InferenceMessage] = Field(min_length=1, max_length=128)
    max_tokens: int = Field(gt=0, le=32768)
    temperature: float = Field(ge=0, le=2)
    correlation_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def embeddings_do_not_chat(self):
        if self.role is ModelRole.EMBEDDINGS:
            raise ValueError("use EmbeddingRequest for the embeddings role")
        return self


class InferenceResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    role: ModelRole
    model: str = Field(min_length=1, max_length=256)
    content: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    load_duration_ms: int | None = Field(default=None, ge=0)
    correlation_id: str | None = Field(default=None, max_length=128)


class EmbeddingRequest(ContractModel):
    contract_version: Literal["v1"] = "v1"
    role: Literal[ModelRole.EMBEDDINGS] = ModelRole.EMBEDDINGS
    inputs: list[str] = Field(min_length=1, max_length=512)
    correlation_id: str | None = Field(default=None, max_length=128)


class EmbeddingResponse(ContractModel):
    contract_version: Literal["v1"] = "v1"
    role: Literal[ModelRole.EMBEDDINGS] = ModelRole.EMBEDDINGS
    model: str = Field(min_length=1, max_length=256)
    embeddings: list[list[float]] = Field(min_length=1)
    load_duration_ms: int | None = Field(default=None, ge=0)
    correlation_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def embedding_dimensions_are_consistent(self):
        lengths = {len(vector) for vector in self.embeddings}
        if 0 in lengths or len(lengths) != 1:
            raise ValueError("embeddings must be non-empty vectors with consistent dimensions")
        return self
