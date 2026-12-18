"""Lever public postings connector (FR-6; ADR-0003).

One GET per employer board returns every posting. Lever's structured `salaryRange` and
`workplaceType` are carried into the `RawPosting` so enrichment prefers them over text
(FR-24, FR-25). Only the US region (`api.lever.co`) is supported: the employer registry holds a
bare slug, which the library reads as the US region (a board on `jobs.eu.lever.co` answers 404
there and is skipped as a missing board).

Board check: the Postings API response carries no company name, so none is reported (the default
`stated_company_name`).
"""

from __future__ import annotations

from datetime import date
from typing import ClassVar, Final

from ats_scrapers.models import Job
from ats_scrapers.scrapers.base import BaseScraper
from ats_scrapers.scrapers.lever import LeverScraper
from pydantic import HttpUrl

from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.ats.mapping import job_fields
from odyssean.connectors.base import FetchContext
from odyssean.domain.employer import Employer
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

POLICY: Final = SourcePolicy(
    source_id="lever",
    display_name="Lever job boards",
    tier=SourceTier.DEFAULT_ON,
    tos_url=HttpUrl("https://github.com/lever/postings-api"),
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=30),
    publication=Publication.AGGREGATE_OK,
    attribution="Job data from public Lever job boards",
    checks_robots_txt=False,
    notes=(
        "Official Postings API docs state published postings are publicly viewable and may be "
        "scraped by third parties (R-03)."
    ),
)


class LeverConnector(AtsConnector):
    vendor = "lever"
    single_document_board = True
    scraper_class: ClassVar[type[BaseScraper]] = LeverScraper
    allowed_hosts = frozenset({"api.lever.co"})
    policy = POLICY

    def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
        return ctx.posting(company_name=employer.name, **job_fields(job))
