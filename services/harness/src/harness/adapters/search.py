from abc import ABC, abstractmethod
from typing import ClassVar, Literal

from harness.adapters.base import VersionedAdapter
from harness.contracts.v1.search import SearchRequest, SearchResponse


class SearchAdapter(VersionedAdapter, ABC):
    contract_version: ClassVar[Literal["v1"]] = "v1"

    @abstractmethod
    async def search(self, request: SearchRequest) -> SearchResponse:
        """Execute a SearXNG JSON search."""
