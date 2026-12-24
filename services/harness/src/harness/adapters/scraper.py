from abc import ABC, abstractmethod
from typing import ClassVar, Literal

from harness.adapters.base import VersionedAdapter
from harness.contracts.v1.scraper import CrawlRequest, CrawlResponse, ScrapeRequest, ScrapeResponse


class ScraperAdapter(VersionedAdapter, ABC):
    contract_version: ClassVar[Literal["v1"]] = "v1"

    @abstractmethod
    async def scrape(self, request: ScrapeRequest) -> ScrapeResponse:
        """Scrape one page through Firecrawl without interactive browser features."""

    @abstractmethod
    async def crawl(self, request: CrawlRequest) -> CrawlResponse:
        """Crawl pages through Firecrawl without interactive browser features."""
