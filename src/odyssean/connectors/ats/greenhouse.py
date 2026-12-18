"""Greenhouse public job-board connector (FR-6; ADR-0003).

One GET per employer board returns every posting with the full description (`content=true`), so
there is no pagination to follow. Pay data is only on the per-job endpoint, which this connector
does not call, so salary stays empty and text enrichment may fill it (FR-25). The employer's
"Location Type" metadata, when set, is the structured workplace value.

Board check: the `content=true` response states the company on each job as `company_name`
(also `name` on `GET /v1/boards/{token}`, which is not requested: no extra request). The first
non-blank `company_name` is the vendor-stated name; the stored posting keeps the registry name.
"""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar, Final

from ats_scrapers.models import Job
from ats_scrapers.scrapers.base import BaseScraper
from ats_scrapers.scrapers.greenhouse import GreenhouseScraper
from pydantic import HttpUrl

from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.ats.mapping import job_fields
from odyssean.connectors.base import FetchContext
from odyssean.domain.employer import Employer
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

_LOCATION_TYPE_LABELS: Final = ("location type", "workplace type", "work model")

POLICY: Final = SourcePolicy(
    source_id="greenhouse",
    display_name="Greenhouse job boards",
    tier=SourceTier.DEFAULT_ON,
    tos_url=HttpUrl("https://docs.greenhouse.io/job-board.html"),
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=30),
    publication=Publication.AGGREGATE_OK,
    attribution="Job data from public Greenhouse job boards",
    checks_robots_txt=False,
    notes="Documented public Job Board API (R-03); no separate developer terms were found.",
)


def _workplace_from_metadata(job: Job) -> str | None:
    metadata = (job.raw or {}).get("metadata")
    for entry in metadata if isinstance(metadata, list) else []:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("name") or "").strip().casefold()
        value = entry.get("value")
        if label in _LOCATION_TYPE_LABELS and isinstance(value, str) and value.strip():
            return value.strip()
    return None


class GreenhouseConnector(AtsConnector):
    vendor = "greenhouse"
    single_document_board = True
    scraper_class: ClassVar[type[BaseScraper]] = GreenhouseScraper
    allowed_hosts = frozenset({"boards-api.greenhouse.io"})
    policy = POLICY

    def scraper_kwargs(self, employer: Employer) -> dict[str, Any]:
        # Passing the name avoids the library's extra board-name request.
        return {"company_name": employer.name}

    def stated_company_name(self, listing: Any) -> str | None:
        jobs = listing.get("jobs") if isinstance(listing, dict) else None
        for job in jobs if isinstance(jobs, list) else []:
            name = job.get("company_name") if isinstance(job, dict) else None
            if isinstance(name, str) and name.strip():
                return name.strip()
        return None

    def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
        fields = job_fields(job)
        fields["workplace_type_raw"] = fields["workplace_type_raw"] or _workplace_from_metadata(job)
        return ctx.posting(company_name=employer.name, **fields)
