from abc import ABC, abstractmethod
from typing import ClassVar, Literal

from harness.adapters.base import VersionedAdapter
from harness.contracts.v1.vector import VectorSearchRequest, VectorSearchResponse, VectorUpsertRequest, VectorUpsertResponse


class VectorAdapter(VersionedAdapter, ABC):
    contract_version: ClassVar[Literal["v1"]] = "v1"

    @abstractmethod
    async def upsert_texts(self, request: VectorUpsertRequest) -> VectorUpsertResponse:
        """Embed and upsert text documents into vector storage."""

    @abstractmethod
    async def search_text(self, request: VectorSearchRequest) -> VectorSearchResponse:
        """Embed a query and search vector storage."""
