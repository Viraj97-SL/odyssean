"""Ashby public job-board connector (FR-6; ADR-0003).

One GET per employer board returns every posting; `includeCompensation=true` (added by the
library) brings the pay tiers. The structured `compensation` salary range, `isRemote` and
`workplaceType` are kept in the `RawPosting` so enrichment prefers them over text (FR-24, FR-25).
When the API answers 404 the library asks Ashby's own hosted board page (`jobs.ashbyhq.com`) to
tell a closed API from a board that no longer exists; that vendor host is declared so a wrong
slug is skipped as a missing board (fetch marked incomplete) instead of failing the source (T-25).

Board check: the public posting API response (`apiVersion`, `jobs`) states no company name, so
none is reported (the default `stated_company_name`).
"""

from __future__ import annotations

from datetime import date
from typing import ClassVar, Final

from ats_scrapers.models import Job
from ats_scrapers.scrapers.ashby import AshbyScraper
from ats_scrapers.scrapers.base import BaseScraper
from pydantic import HttpUrl

from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.ats.mapping import job_fields
from odyssean.connectors.base import FetchContext
from odyssean.domain.employer import Employer
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

POLICY: Final = SourcePolicy(
    source_id="ashby",
    display_name="Ashby job boards",
    tier=SourceTier.DEFAULT_ON,
    tos_url=HttpUrl("https://developers.ashbyhq.com/docs/public-job-posting-api"),
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=30),
    publication=Publication.AGGREGATE_OK,
    attribution="Job data from public Ashby job boards",
    checks_robots_txt=False,
    notes="Documented public job posting API for custom careers pages (R-03).",
)


class AshbyConnector(AtsConnector):
    vendor = "ashby"
    single_document_board = True
    scraper_class: ClassVar[type[BaseScraper]] = AshbyScraper
    allowed_hosts = frozenset({"api.ashbyhq.com", "jobs.ashbyhq.com"})
    policy = POLICY

    def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
        return ctx.posting(company_name=employer.name, **job_fields(job))
