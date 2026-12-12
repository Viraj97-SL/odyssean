"""Shared base for keyed, paged search-API connectors such as Adzuna and Reed (FR-13).

Unlike an ATS board, a search API never shows "the whole source", so these connectors always
mark the fetch incomplete: a job missing from the latest results has not necessarily closed, and
lifecycle closure (FR-31) must not act on it. Without credentials the connector sends nothing and
reports why. Queries cover every AI/ML role family of the taxonomy (SPEC-001, FR-21), not one
person's target roles as in v0.x.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar, Final

from odyssean.connectors.base import FetchContext
from odyssean.connectors.http.client import HttpClient, SourceClient
from odyssean.domain.errors import ParseError, SourceUnavailable
from odyssean.domain.policy import SourcePolicy
from odyssean.domain.raw import RawPosting

logger = logging.getLogger("odyssean.connectors.search_api")

HTTP_OK: Final = 200

# AI/ML-targeted searches, UK-wide. Phrases are deliberately plain so both engines' keyword
# matching returns the usual titles. "data engineer" and "data analyst" were dropped: they spent
# quota on non-AI/ML families (T81-yield2).
SEARCH_QUERIES: Final[tuple[str, ...]] = (
    "machine learning engineer",
    "data scientist",
    "AI engineer",
    "research scientist machine learning",
    "MLOps engineer",
    "LLM engineer",
    "generative AI engineer",
    "applied scientist",
    "NLP engineer",
    "computer vision engineer",
    "AI research engineer",
)

UNCONFIGURED_REASON: Final = "not configured: no credentials set, nothing was requested"
SEARCH_REASON: Final = "keyword search window: absence from results does not mean a job closed"


def positive_decimal(value: object) -> Decimal | None:
    """A strictly positive number as a Decimal; zero, hidden or malformed values become None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number > 0 else None


def clean_text(value: object) -> str | None:
    """A stripped string, or None when absent or blank."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


class SearchApiConnector(ABC):
    """A keyed search API fetched per role-family query, page by page."""

    policy: SourcePolicy
    allowed_hosts: ClassVar[frozenset[str]]
    page_size: ClassVar[int]
    max_pages: ClassVar[int]

    def build_client(self, shared: HttpClient) -> SourceClient:
        """The per-source client; the declared hosts are always passed."""
        return shared.for_source(
            self.policy.source_id,
            self.policy.rate_limit,
            allowed_hosts=self.allowed_hosts,
            checks_robots_txt=self.policy.checks_robots_txt,
        )

    @abstractmethod
    def is_configured(self) -> bool:
        """True when every credential this source needs is set."""

    @abstractmethod
    def request_for(self, query: str, page: int) -> tuple[str, dict[str, str], dict[str, str]]:
        """The URL, query parameters and headers for one page (page numbers start at 1)."""

    @abstractmethod
    def results(self, data: object) -> list[dict[str, Any]]:
        """The result objects of a decoded response; raise `ParseError` on a wrong shape."""

    @abstractmethod
    def item_id(self, item: dict[str, Any]) -> str:
        """The source's stable id for a result; raise `ParseError` when it has none."""

    @abstractmethod
    def to_posting(self, ctx: FetchContext, item: dict[str, Any]) -> RawPosting:
        """Map one result to a `RawPosting`, keeping the vendor fields in `payload`."""

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        if not self.is_configured():
            ctx.stats.mark_incomplete(UNCONFIGURED_REASON)
            logger.info("%s skipped: %s", self.policy.source_id, UNCONFIGURED_REASON)
            return
        ctx.stats.mark_incomplete(SEARCH_REASON)
        seen: set[str] = set()
        for query in SEARCH_QUERIES:
            async for posting in self._query(ctx, query, seen):
                yield posting
                if ctx.cap_reached():
                    ctx.stats.mark_incomplete(f"cap of {ctx.max_postings} postings reached")
                    return

    async def _query(
        self, ctx: FetchContext, query: str, seen: set[str]
    ) -> AsyncIterator[RawPosting]:
        for page in range(1, self.max_pages + 1):
            items = await self._page(ctx, query, page)
            for item in items:
                posting = self._map(ctx, item, seen)
                if posting is not None:
                    yield posting
            if len(items) < self.page_size:
                return

    async def _page(self, ctx: FetchContext, query: str, page: int) -> list[dict[str, Any]]:
        url, params, headers = self.request_for(query, page)
        response = await ctx.http.get(url, params=params, headers=headers)
        if response.status_code != HTTP_OK:
            raise SourceUnavailable(
                f"HTTP {response.status_code} from {self.policy.source_id} search",
                source=self.policy.source_id,
                status_code=response.status_code,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ParseError("response was not JSON", source=self.policy.source_id) from exc
        ctx.stats.pages_fetched += 1
        return self.results(data)

    def _map(self, ctx: FetchContext, item: dict[str, Any], seen: set[str]) -> RawPosting | None:
        try:
            source_job_id = self.item_id(item)
            if source_job_id in seen:  # the same ad matches several role queries
                return None
            posting = self.to_posting(ctx, item)
        except ParseError as exc:
            logger.warning("%s skipped a malformed result: %s", self.policy.source_id, exc.message)
            return None
        seen.add(source_job_id)
        return posting
