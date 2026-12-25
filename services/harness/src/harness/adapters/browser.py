from abc import ABC, abstractmethod
from typing import ClassVar, Literal

from harness.adapters.base import VersionedAdapter
from harness.contracts.v1.browser import BrowserRenderRequest, BrowserRenderResponse


class BrowserAdapter(VersionedAdapter, ABC):
    contract_version: ClassVar[Literal["v1"]] = "v1"

    @abstractmethod
    async def render(self, request: BrowserRenderRequest) -> BrowserRenderResponse:
        """Render one page through the isolated browser service."""
