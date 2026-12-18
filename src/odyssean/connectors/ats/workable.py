"""Workable connector (FR-7, AC-7) on the `ats-scrapers` adapter base (ADR-0003).

Uses the public careers-widget endpoint on `apply.workable.com` (`details=true` returns the
description). The library falls back to per-posting JSON and Markdown on the same host when the
widget omits a body, so one declared host covers every request. The widget publishes no pay, so
salary fields stay `None`.

Board check: the widget response states the account's company as its top-level `name`; that is
the vendor-stated name. The stored posting keeps the registry name.
"""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

from ats_scrapers.models import Job
from ats_scrapers.scrapers.base import BaseScraper
from ats_scrapers.scrapers.workable import WorkableScraper

from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.ats.job_mapping import posting_from_job
from odyssean.connectors.base import FetchContext
from odyssean.domain.employer import Employer
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

_POLICY = SourcePolicy(
    source_id="workable",
    display_name="Workable job boards",
    tier=SourceTier.DEFAULT_ON,
    tos_url="https://www.workable.com/terms",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=30),
    publication=Publication.AGGREGATE_NONCOMMERCIAL,
    attribution="Postings from Workable public job boards",
    checks_robots_txt=False,
    notes=(
        "Careers-widget endpoint, no key, rate limit unpublished (R-03 S15, unverified). "
        "Aggregate publication terms were not obtained, so only non-commercial snapshots use it."
    ),
)


class WorkableConnector(AtsConnector):
    vendor = "workable"
    single_document_board = True
    scraper_class: ClassVar[type[BaseScraper]] = WorkableScraper
    allowed_hosts = frozenset({"apply.workable.com"})
    policy = _POLICY

    def stated_company_name(self, listing: Any) -> str | None:
        name = listing.get("name") if isinstance(listing, dict) else None
        return name.strip() if isinstance(name, str) and name.strip() else None

    def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
        return posting_from_job(ctx, employer, job)
