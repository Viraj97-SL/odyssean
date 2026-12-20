"""Reed connector (FR-13; ported from v0.x, now opt-in and bring-your-own-key).

Official UK job-seeker API: `https://www.reed.co.uk/api/1.0/search`, HTTP Basic auth with the
user's API key as username and an empty password (R-03 section 2.1). The docs page states no
terms or rate limits, so the policy treats Reed like Adzuna (non-commercial, aggregate only) and
the rate limit is a conservative guess. Search results carry an ad snippet; a salary of 0 or null
means the advertiser hid it. The period of a Reed salary is not stated in search results, so it is
left unset rather than guessed. Work model is left to enrichment (FR-24).
"""

from __future__ import annotations

import base64
from datetime import date, datetime
from typing import Any, ClassVar, Final

from pydantic import SecretStr

from odyssean.config.settings import Settings
from odyssean.connectors.base import FetchContext
from odyssean.connectors.queries import search_queries
from odyssean.connectors.search_api import (
    SEARCH_QUERIES,
    SearchApiConnector,
    clean_text,
    positive_decimal,
)
from odyssean.domain.errors import ParseError, PolicyViolation
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

SOURCE_ID: Final = "reed"
SEARCH_URL: Final = "https://www.reed.co.uk/api/1.0/search"
PAGE_SIZE: Final = 100  # Reed's maximum resultsToTake
MAX_PAGES: Final = 3
REED_DATE_FORMAT: Final = "%d/%m/%Y"

POLICY: Final = SourcePolicy(
    source_id=SOURCE_ID,
    display_name="Reed",
    uk_focused=True,
    tier=SourceTier.OPT_IN,
    tos_url="https://www.reed.co.uk/developers/jobseeker",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=10, burst=1, daily_quota=400),
    publication=Publication.AGGREGATE_NONCOMMERCIAL,
    attribution="Jobs data provided by Reed.co.uk",
    requires_credentials=["ODYSSEAN_SOURCES_REED_API_KEY"],
    checks_robots_txt=False,
    personal_use_only=True,
    notes=(
        "The API docs page states no usage terms or rate limits (R-03 section 2.1, section 8); "
        "contact Reed before publishing anything derived. 10 per minute and 400 per day are "
        "conservative guesses, not documented values."
    ),
)


class ReedConnector(SearchApiConnector):
    """Reed UK search, one query per phrase of the role scope (AI/ML unless widened)."""

    allowed_hosts: ClassVar[frozenset[str]] = frozenset({"www.reed.co.uk"})
    page_size: ClassVar[int] = PAGE_SIZE
    max_pages: ClassVar[int] = MAX_PAGES
    policy = POLICY

    def __init__(
        self, api_key: SecretStr | None = None, *, queries: tuple[str, ...] = SEARCH_QUERIES
    ) -> None:
        self._api_key = api_key
        self.queries = queries

    @classmethod
    def from_settings(cls, settings: Settings) -> ReedConnector:
        return cls(settings.sources.reed_api_key, queries=search_queries(settings.role_scope))

    def is_configured(self) -> bool:
        return self._api_key is not None and bool(self._api_key.get_secret_value().strip())

    def request_for(self, query: str, page: int) -> tuple[str, dict[str, str], dict[str, str]]:
        if self._api_key is None:
            raise PolicyViolation("Reed API key is not set", source=SOURCE_ID)
        token = base64.b64encode(f"{self._api_key.get_secret_value()}:".encode()).decode("ascii")
        params = {
            "keywords": query,
            "resultsToTake": str(PAGE_SIZE),
            "resultsToSkip": str((page - 1) * PAGE_SIZE),
        }
        return SEARCH_URL, params, {"Authorization": f"Basic {token}"}

    def results(self, data: object) -> list[dict[str, Any]]:
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ParseError("Reed response has no results list", source=SOURCE_ID)
        return [item for item in items if isinstance(item, dict)]

    def item_id(self, item: dict[str, Any]) -> str:
        raw_id = item.get("jobId")
        if raw_id is None or not str(raw_id).strip():
            raise ParseError("Reed result has no jobId", source=SOURCE_ID)
        return str(raw_id).strip()

    def to_posting(self, ctx: FetchContext, item: dict[str, Any]) -> RawPosting:
        salary_min = positive_decimal(item.get("minimumSalary"))
        salary_max = positive_decimal(item.get("maximumSalary"))
        has_salary = salary_min is not None or salary_max is not None
        return ctx.posting(
            source_job_id=self.item_id(item),
            source_url=clean_text(item.get("jobUrl")),
            apply_url=clean_text(item.get("externalUrl")),
            title=clean_text(item.get("jobTitle")),
            company_name=clean_text(item.get("employerName")),
            location_raw=clean_text(item.get("locationName")),
            description=clean_text(item.get("jobDescription")),
            posted_at_raw=_posted_at(item),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=(clean_text(item.get("currency")) or "GBP") if has_salary else None,
            payload=item,
        )


def _posted_at(item: dict[str, Any]) -> str | None:
    """Reed dates are dd/mm/yyyy; give the normaliser an unambiguous ISO date when possible."""
    text = clean_text(item.get("date")) or clean_text(item.get("datePosted"))
    if text is None:
        return None
    try:
        return datetime.strptime(text[:10], REED_DATE_FORMAT).date().isoformat()
    except ValueError:
        return text
