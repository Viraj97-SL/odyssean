"""Base class for ATS connectors built on `ats-scrapers` (FR-3, FR-14; ADR-0003).

A concrete connector (T30 onwards) names its vendor, its scraper class, the hosts it may contact
and its `SourcePolicy`, and maps a library `Job` to a `RawPosting`. The base class does the rest:
builds the constrained client, bridges the library onto it, fetches each active employer board of
its vendor, maps failures to typed errors, and keeps the completeness flag honest (FR-31):

- an empty board is suspicious (a wrong slug looks the same) so it marks the fetch incomplete and
  jobs are not closed on it (SPEC-001 section 9);
- a 404 board is skipped and marks the fetch incomplete, so one wrong slug does not fail the
  whole source; likewise a board whose response exceeds the size cap (`ResponseTooLarge`),
  which is skipped and flagged so lifecycle never closes jobs on it; any other typed error
  propagates for the runner's per-source isolation;
- hitting `max_postings` marks the fetch incomplete;
- the library hides failed per-posting detail requests (even a `PolicyViolation`) as a posting
  without a description, so the bridge counts them and the fetch is marked incomplete with the
  count and error kinds, which makes the source degraded.

No `ats_scrapers` type crosses the connector boundary except inside `to_posting`.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import AsyncIterator
from typing import Any, ClassVar

from ats_scrapers.models import Job
from ats_scrapers.scrapers.base import BaseScraper

from odyssean.connectors.ats.bridge import (
    fetch_board_jobs,
    first_response_body,
    make_scraper,
    swallowed_failures,
)
from odyssean.connectors.base import FetchContext
from odyssean.connectors.http.client import (
    ATS_BOARD_MAX_RESPONSE_BYTES,
    HttpClient,
    SourceClient,
)
from odyssean.domain.employer import Employer
from odyssean.domain.errors import BoardNotFound, ResponseTooLarge
from odyssean.domain.policy import SourcePolicy
from odyssean.domain.raw import RawPosting


class AtsConnector(ABC):
    """An ATS vendor connector; subclasses declare vendor, scraper, hosts and policy."""

    vendor: ClassVar[str]  # matches `Employer.ats_vendor`
    scraper_class: ClassVar[type[BaseScraper]]
    allowed_hosts: ClassVar[frozenset[str]]
    policy: SourcePolicy
    # True when one request returns the whole board as a single JSON document; such a vendor gets
    # the larger `max_response_bytes` cap, paged or per-posting vendors keep the shared default.
    single_document_board: ClassVar[bool] = False

    def __init__(self, max_response_bytes: int = ATS_BOARD_MAX_RESPONSE_BYTES) -> None:
        self.max_response_bytes = max_response_bytes

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        is_concrete = not getattr(cls.to_posting, "__isabstractmethod__", False)
        if is_concrete and not getattr(cls, "allowed_hosts", None):
            raise TypeError(f"{cls.__name__} must declare a non-empty allowed_hosts (T-25)")

    def build_client(self, shared: HttpClient) -> SourceClient:
        """The per-source client; the declared hosts are always passed."""
        return shared.for_source(
            self.policy.source_id,
            self.policy.rate_limit,
            allowed_hosts=self.allowed_hosts,
            checks_robots_txt=self.policy.checks_robots_txt,
            max_response_bytes=self.max_response_bytes if self.single_document_board else None,
        )

    def scraper_kwargs(self, employer: Employer) -> dict[str, Any]:
        """Extra constructor arguments for this vendor's scraper (for example a region)."""
        return {}

    def stated_company_name(self, listing: Any) -> str | None:
        """The company name this vendor's board response states, or None.

        `listing` is the first response of the board fetch, parsed from JSON. The default is None:
        a vendor overrides this only when its public API itself names the company, and says in
        its docstring which field is read. The registry or slug name is never a stand-in.
        """
        return None

    @abstractmethod
    def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
        """Map one library job to a `RawPosting`, keeping the vendor's structured fields."""

    def _boards(self, ctx: FetchContext) -> list[Employer]:
        return [
            e
            for e in ctx.employers
            if e.active and e.ats_vendor == self.vendor and e.board_slug is not None
        ]

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        for employer in self._boards(ctx):
            if ctx.cap_reached():
                ctx.stats.mark_incomplete(f"cap of {ctx.max_postings} postings reached")
                return
            jobs = await self._board_jobs(ctx, employer)
            for job in jobs:
                if ctx.cap_reached():
                    ctx.stats.mark_incomplete(f"cap of {ctx.max_postings} postings reached")
                    return
                yield self.to_posting(ctx, employer, job)

    async def _board_jobs(self, ctx: FetchContext, employer: Employer) -> list[Job]:
        slug = str(employer.board_slug)
        scraper = make_scraper(
            self.scraper_class,
            slug,
            ctx.http,
            keep_first_body=ctx.board_names is not None,
            **self.scraper_kwargs(employer),
        )
        try:
            jobs = await fetch_board_jobs(scraper, source=self.policy.source_id)
        except BoardNotFound:
            ctx.stats.mark_incomplete(f"board not found: {self.vendor}/{slug}")
            return []
        except ResponseTooLarge:
            ctx.stats.mark_incomplete(f"response too large, board skipped: {self.vendor}/{slug}")
            return []
        ctx.stats.pages_fetched += 1
        self._record_stated_name(ctx, scraper, slug)
        self._flag_hidden_failures(ctx, scraper, slug)
        if not jobs:
            ctx.stats.mark_incomplete(f"empty board: {self.vendor}/{slug}")
        return jobs

    def _record_stated_name(self, ctx: FetchContext, scraper: BaseScraper, slug: str) -> None:
        if ctx.board_names is None:
            return
        body = first_response_body(scraper)
        if body is None:
            return
        try:
            name = self.stated_company_name(json.loads(body))
        except ValueError:  # not JSON: the vendor stated nothing we can read
            return
        if name:
            ctx.board_names[slug] = name

    def _flag_hidden_failures(self, ctx: FetchContext, scraper: BaseScraper, slug: str) -> None:
        failures = swallowed_failures(scraper)
        if not failures:
            return
        ctx.stats.detail_failures += len(failures)
        kinds = Counter(failures)
        summary = ", ".join(f"{kind} x{count}" for kind, count in sorted(kinds.items()))
        ctx.stats.mark_incomplete(
            f"{len(failures)} posting detail fetches failed ({summary}): {self.vendor}/{slug}"
        )
