"""SmartRecruiters connector (FR-7, AC-7) on the `ats-scrapers` adapter base (ADR-0003).

The library's SmartRecruiters scraper passed the recorded fixtures (listing plus per-posting
detail, both on `api.smartrecruiters.com`), so no first-party parser is needed. The public
postings API publishes no pay, so salary fields stay `None`.
"""

from __future__ import annotations

from datetime import date
from typing import ClassVar

from ats_scrapers.models import Job
from ats_scrapers.scrapers.base import BaseScraper
from ats_scrapers.scrapers.smartrecruiters import SmartRecruitersScraper

from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.ats.job_mapping import posting_from_job
from odyssean.connectors.base import FetchContext
from odyssean.domain.employer import Employer
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

_POLICY = SourcePolicy(
    source_id="smartrecruiters",
    display_name="SmartRecruiters job boards",
    tier=SourceTier.DEFAULT_ON,
    tos_url="https://www.smartrecruiters.com/legal/",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=60),
    publication=Publication.AGGREGATE_NONCOMMERCIAL,
    attribution="Postings from SmartRecruiters public job boards",
    checks_robots_txt=False,
    notes=(
        "Public postings API read without a key (R-03 S16, unverified). Aggregate publication "
        "terms were not obtained, so only non-commercial snapshots use it until confirmed."
    ),
)


class SmartRecruitersConnector(AtsConnector):
    vendor = "smartrecruiters"
    scraper_class: ClassVar[type[BaseScraper]] = SmartRecruitersScraper
    allowed_hosts = frozenset({"api.smartrecruiters.com"})
    policy = _POLICY

    def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
        return posting_from_job(ctx, employer, job)
