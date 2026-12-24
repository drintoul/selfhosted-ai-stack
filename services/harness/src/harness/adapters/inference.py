from abc import ABC, abstractmethod
from typing import ClassVar, Literal

from harness.adapters.base import VersionedAdapter
from harness.contracts.v1.inference import EmbeddingRequest, EmbeddingResponse, InferenceRequest, InferenceResponse


class InferenceAdapter(VersionedAdapter, ABC):
    contract_version: ClassVar[Literal["v1"]] = "v1"

    @abstractmethod
    async def generate(self, request: InferenceRequest) -> InferenceResponse:
        """Generate a chat/completion response for router or synthesizer roles."""

    @abstractmethod
    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        """Generate embeddings for the embeddings role."""
