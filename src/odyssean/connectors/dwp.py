"""DWP Work Hub connector (FR-11, AC-11): a low-rate, personal-use HTML source.

Terms (R-03, reviewed 2026-12-12): "reasonable use of computer tools to copy or scrape
information" is allowed, large-scale use must be attributed to DWP, output is for the user's own
personal use and not for business or commercial purposes. So the policy is `default_on`,
`personal_use_only`, `aggregate_noncommercial` with the DWP attribution, two requests a minute,
and `robots.txt` is checked before every host's first request.

WARNING, selectors unverified: on 2026-12-12 the live site answered HTTP 403 to our identifying
User-Agent (and we do not disguise the client), so no real results page could be recorded. The
markup this module reads (`li.search-result` with `data-job-id`, `p.employer`, `p.location`,
`p.salary`, `p.closing-date`, `a[rel=next]`, `ul.search-results`) is an assumption, documented in
`tests/fixtures/dwp/README.md`. If the layout differs the connector raises `ParseError`; if the
site keeps blocking it raises `SourceUnavailable`. It never returns guessed data.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from typing import Final
from urllib.parse import urljoin

from odyssean.connectors.base import FetchContext
from odyssean.connectors.fetching import get_ok
from odyssean.connectors.http.client import HttpClient, SourceClient
from odyssean.connectors.queries import DWP_AI_ML_QUERIES
from odyssean.domain.errors import ParseError
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

SOURCE_ID: Final = "dwp_work_hub"
HOST: Final = "www.jobs.service.gov.uk"
SEARCH_URL: Final = f"https://{HOST}/jobs"
DEFAULT_QUERIES: Final = DWP_AI_ML_QUERIES  # the `it` role scope widens them (SPEC-006 FR-22)
DEFAULT_LOCATION: Final = "London"
DEFAULT_MAX_PAGES: Final = 2
MAX_TEXT_CHARS: Final = 300
_FIELD_CLASSES: Final = {
    "employer": "employer",
    "location": "location",
    "salary": "salary",
    "closing-date": "closing",
}
_NO_SALARY: Final = re.compile(r"^(?:not specified|not disclosed|none|n/a)\b", re.IGNORECASE)

DWP_POLICY: Final = SourcePolicy(
    source_id=SOURCE_ID,
    display_name="DWP Work Hub",
    uk_focused=True,
    tier=SourceTier.OPT_IN,
    tos_url="https://www.jobs.service.gov.uk/terms-of-use",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=2),
    publication=Publication.AGGREGATE_NONCOMMERCIAL,
    attribution="Source: Department for Work and Pensions (DWP) Work Hub, jobs.service.gov.uk.",
    checks_robots_txt=True,
    personal_use_only=True,
    notes=(
        "Terms: personal use only, no business or commercial use, attribute DWP for large-scale "
        "use. The site answered 403 to our User-Agent on 2026-12-12; selectors are unverified."
    ),
)


@dataclass
class Listing:
    """One search result as the page shows it."""

    job_id: str
    title: str = ""
    href: str = ""
    employer: str | None = None
    location: str | None = None
    salary_text: str | None = None
    closing_text: str | None = None


@dataclass
class ResultsPage:
    listings: list[Listing] = field(default_factory=list)
    next_href: str | None = None
    has_results_list: bool = False


def _classes(attrs: dict[str, str | None]) -> set[str]:
    return set((attrs.get("class") or "").split())


class _ResultsParser(HTMLParser):
    """Collects listings; tolerant of unknown tags, bounded text per field."""

    def __init__(self) -> None:
        super().__init__()
        self.page = ResultsPage()
        self._item: Listing | None = None
        self._field: tuple[str, str] | None = None  # (field name, closing tag)
        self._in_title_link = False
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        classes = _classes(attributes)
        if "search-results" in classes:
            self.page.has_results_list = True
        if tag == "li" and "search-result" in classes:
            job_id = (attributes.get("data-job-id") or "").strip()
            self._item = Listing(job_id=job_id)
            return
        if tag == "a" and "next" in (attributes.get("rel") or "").split():
            self.page.next_href = attributes.get("href")
        if self._item is None:
            return
        if tag == "a" and not self._item.href:
            self._item.href = attributes.get("href") or ""
            self._in_title_link = True
            self._buffer = []
        for css, name in _FIELD_CLASSES.items():
            if css in classes and self._field is None:
                self._field = (name, tag)
                self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._in_title_link or self._field is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        item = self._item
        if item is None:
            return
        if tag == "a" and self._in_title_link:
            item.title = _text(self._buffer)
            self._in_title_link = False
        elif self._field is not None and tag == self._field[1]:
            _set_field(item, self._field[0], _text(self._buffer))
            self._field = None
        elif tag == "li":
            self.page.listings.append(item)
            self._item = None


def _text(parts: list[str]) -> str:
    return " ".join("".join(parts).split())[:MAX_TEXT_CHARS]


def _set_field(item: Listing, name: str, value: str) -> None:
    """Store a field's text on the listing; blank text and 'not specified' salaries become None."""
    cleaned: str | None = value or None
    if name == "salary" and cleaned is not None and _NO_SALARY.match(cleaned):
        cleaned = None
    target = {"salary": "salary_text", "closing": "closing_text"}.get(name, name)
    setattr(item, target, cleaned)


def parse_results(page_html: str) -> ResultsPage:
    """Parse one results page; `has_results_list` is False when the layout is not recognised."""
    parser = _ResultsParser()
    parser.feed(page_html)
    parser.close()
    page = parser.page
    page.listings = [item for item in page.listings if item.job_id and item.title]
    return page


class DwpConnector:
    """Searches Work Hub for each query, a few pages deep, at the declared low rate."""

    policy = DWP_POLICY
    allowed_hosts: frozenset[str] = frozenset({HOST})

    def __init__(
        self,
        *,
        queries: tuple[str, ...] = DEFAULT_QUERIES,
        location: str = DEFAULT_LOCATION,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> None:
        self.queries = queries
        self._location = location
        self._max_pages = max_pages

    def build_client(self, shared: HttpClient) -> SourceClient:
        return shared.for_source(
            self.policy.source_id,
            self.policy.rate_limit,
            allowed_hosts=self.allowed_hosts,
            checks_robots_txt=self.policy.checks_robots_txt,
        )

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        seen: set[str] = set()
        for query in self.queries:
            async for listing in self._query_listings(ctx, query):
                if listing.job_id in seen:
                    continue
                if ctx.cap_reached():
                    ctx.stats.mark_incomplete(f"cap of {ctx.max_postings} postings reached")
                    return
                seen.add(listing.job_id)
                yield self._posting(ctx, listing)

    async def _query_listings(self, ctx: FetchContext, query: str) -> AsyncIterator[Listing]:
        url: str | None = SEARCH_URL
        params: dict[str, str] | None = {"q": query, "location": self._location}
        for number in range(1, self._max_pages + 1):
            if url is None:
                return
            response = await get_ok(ctx.http, url, params=params)
            ctx.stats.pages_fetched += 1
            page = parse_results(response.text)
            if not page.has_results_list:
                raise ParseError("Work Hub results layout not recognised", source=SOURCE_ID)
            for listing in page.listings:
                yield listing
            url, params = (urljoin(SEARCH_URL, page.next_href) if page.next_href else None), None
            if url is not None and number == self._max_pages:
                ctx.stats.mark_incomplete(f"page cap of {self._max_pages} reached for a query")

    def _posting(self, ctx: FetchContext, listing: Listing) -> RawPosting:
        facts = [
            t
            for t in (
                f"Salary: {listing.salary_text}" if listing.salary_text else None,
                listing.closing_text,
            )
            if t
        ]
        return ctx.posting(
            source_job_id=listing.job_id,
            source_url=urljoin(SEARCH_URL, listing.href),
            title=listing.title,
            company_name=listing.employer,
            location_raw=listing.location,
            description=". ".join(facts) or None,
            payload={"salary_text": listing.salary_text, "closing_text": listing.closing_text},
        )
