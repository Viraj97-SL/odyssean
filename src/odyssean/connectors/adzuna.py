"""Adzuna connector (FR-13; ported from v0.x, now opt-in and bring-your-own-key).

Official UK search API: `https://api.adzuna.com/v1/api/jobs/gb/search/{page}`, authenticated with
the user's own `app_id` and `app_key` (R-03 section 2.1; a second account counts as misuse of the
terms). Results are an ad snippet plus structured fields. Adzuna's own salary estimates
(`salary_is_predicted` = "1") are not advertised pay, so they stay in `payload` and are not
copied into the salary fields. Work model is not guessed here; enrichment does it (FR-24).
"""

from __future__ import annotations

from datetime import date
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

SOURCE_ID: Final = "adzuna"
SEARCH_URL: Final = "https://api.adzuna.com/v1/api/jobs/gb/search"
MAX_DAYS_OLD: Final = 14
PAGE_SIZE: Final = 50  # Adzuna's maximum results_per_page
MAX_PAGES: Final = 4

POLICY: Final = SourcePolicy(
    source_id=SOURCE_ID,
    display_name="Adzuna",
    uk_focused=True,
    tier=SourceTier.OPT_IN,
    tos_url="https://developer.adzuna.com/docs/terms_of_service",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=15, burst=1, daily_quota=200),
    publication=Publication.AGGREGATE_NONCOMMERCIAL,
    attribution="Jobs data provided by Adzuna (The Adzuna API)",
    requires_credentials=["ODYSSEAN_SOURCES_ADZUNA_APP_ID", "ODYSSEAN_SOURCES_ADZUNA_APP_KEY"],
    checks_robots_txt=False,
    personal_use_only=True,
    notes=(
        "Personal job search and research with credit are allowed; commercial analysis or resale "
        "needs Adzuna's written agreement (R-03 section 2.1). Rate limits are per the user's own "
        "account; 15 per minute and 200 per day are conservative, not documented, values."
    ),
)


class AdzunaConnector(SearchApiConnector):
    """Adzuna UK search, one query per phrase of the role scope (AI/ML unless widened)."""

    allowed_hosts: ClassVar[frozenset[str]] = frozenset({"api.adzuna.com"})
    page_size: ClassVar[int] = PAGE_SIZE
    max_pages: ClassVar[int] = MAX_PAGES
    policy = POLICY

    def __init__(
        self,
        app_id: SecretStr | None = None,
        app_key: SecretStr | None = None,
        *,
        queries: tuple[str, ...] = SEARCH_QUERIES,
    ) -> None:
        self._app_id = app_id
        self._app_key = app_key
        self.queries = queries

    @classmethod
    def from_settings(cls, settings: Settings) -> AdzunaConnector:
        return cls(
            settings.sources.adzuna_app_id,
            settings.sources.adzuna_app_key,
            queries=search_queries(settings.role_scope),
        )

    def is_configured(self) -> bool:
        return all(
            secret is not None and secret.get_secret_value().strip()
            for secret in (self._app_id, self._app_key)
        )

    def request_for(self, query: str, page: int) -> tuple[str, dict[str, str], dict[str, str]]:
        if self._app_id is None or self._app_key is None:
            raise PolicyViolation("Adzuna credentials are not set", source=SOURCE_ID)
        params = {
            "app_id": self._app_id.get_secret_value(),
            "app_key": self._app_key.get_secret_value(),
            "results_per_page": str(PAGE_SIZE),
            "what": query,
            "sort_by": "date",
            "max_days_old": str(MAX_DAYS_OLD),
            "content-type": "application/json",
        }
        return f"{SEARCH_URL}/{page}", params, {}

    def results(self, data: object) -> list[dict[str, Any]]:
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ParseError("Adzuna response has no results list", source=SOURCE_ID)
        return [item for item in items if isinstance(item, dict)]

    def item_id(self, item: dict[str, Any]) -> str:
        raw_id = item.get("id")
        if raw_id is None or not str(raw_id).strip():
            raise ParseError("Adzuna result has no id", source=SOURCE_ID)
        return str(raw_id).strip()

    def to_posting(self, ctx: FetchContext, item: dict[str, Any]) -> RawPosting:
        advertised = str(item.get("salary_is_predicted")) != "1"
        salary_min = positive_decimal(item.get("salary_min")) if advertised else None
        salary_max = positive_decimal(item.get("salary_max")) if advertised else None
        has_salary = salary_min is not None or salary_max is not None
        company = item.get("company")
        location = item.get("location")
        return ctx.posting(
            source_job_id=self.item_id(item),
            source_url=clean_text(item.get("redirect_url")),
            title=clean_text(item.get("title")),
            company_name=clean_text(company.get("display_name"))
            if isinstance(company, dict)
            else None,
            location_raw=clean_text(location.get("display_name"))
            if isinstance(location, dict)
            else None,
            description=clean_text(item.get("description")),
            posted_at_raw=clean_text(item.get("created")),
            employment_type_raw=_employment_type(item),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency="GBP" if has_salary else None,
            salary_period_raw="year" if has_salary else None,
            payload=item,
        )


def _employment_type(item: dict[str, Any]) -> str | None:
    parts = [clean_text(item.get("contract_time")), clean_text(item.get("contract_type"))]
    joined = " ".join(part for part in parts if part)
    return joined or None
