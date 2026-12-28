from abc import ABC, abstractmethod
from typing import Any, ClassVar, Literal

from harness.adapters.base import VersionedAdapter

from harness.contracts.v1.vector import (
    VectorCollectionStatus,
    VectorDeleteRequest,
    VectorDeleteResponse,
    VectorSearchRequest,
    VectorSearchResponse,
    VectorUpsertRequest,
    VectorUpsertResponse,
)


class VectorAdapter(VersionedAdapter, ABC):
    contract_version: ClassVar[Literal["v1"]] = "v1"

    @abstractmethod
    async def upsert_texts(self, request: VectorUpsertRequest) -> VectorUpsertResponse:
        """Embed and upsert text documents into vector storage."""

    @abstractmethod
    async def search_text(self, request: VectorSearchRequest) -> VectorSearchResponse:
        """Embed a query and search vector storage."""

    @abstractmethod
    async def collection_status(self, correlation_id: str | None = None) -> VectorCollectionStatus:
        """Return vector collection status without creating the collection."""

    @abstractmethod
    async def get_point_payloads(self, ids: list[str], correlation_id: str | None = None) -> dict[str, dict[str, Any]]:
        """Return payload objects for existing point IDs, keyed by point ID."""

    @abstractmethod
    async def delete_point_ids(self, ids: list[str], correlation_id: str | None = None) -> VectorDeleteResponse:
        """Delete explicit point IDs idempotently."""

    @abstractmethod
    async def delete_by_metadata(self, request: VectorDeleteRequest) -> VectorDeleteResponse:
        """Delete points matching all supplied metadata selectors."""
