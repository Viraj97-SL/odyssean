"""Shared mapping from an `ats-scrapers` `Job` to a `RawPosting` (AC-6, AC-7).

Vendor-specific connectors call this and add what only they know. Structured fields that have no
`RawPosting` column (department, team, requisition id, language) travel in `payload`, so the
normaliser can read them without any `ats_scrapers` type crossing the connector boundary.
Absent pay stays `None`; it is never defaulted to zero.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ats_scrapers.models import Job

from atalanta.connectors.base import FetchContext
from atalanta.domain.employer import Employer
from atalanta.domain.raw import RawPosting

_PAYLOAD_FIELDS = (
    "department", "team", "requisition_id", "job_category", "language", "is_remote",
)  # fmt: skip


def _decimal(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _workplace(job: Job) -> str | None:
    if job.workplace_type:
        return str(job.workplace_type)
    return "remote" if job.is_remote else None


def posting_from_job(
    ctx: FetchContext,
    employer: Employer,
    job: Job,
    *,
    extra_payload: dict[str, Any] | None = None,
) -> RawPosting:
    """Build the `RawPosting` for one library job, counting it in the fetch stats."""
    payload: dict[str, Any] = {
        name: value for name in _PAYLOAD_FIELDS if (value := getattr(job, name, None)) is not None
    }
    payload["employer_slug"] = employer.board_slug
    payload.update(extra_payload or {})
    return ctx.posting(
        source_job_id=str(job.ats_id or job.url),
        source_url=str(job.url),
        apply_url=str(job.apply_url) if job.apply_url else None,
        title=job.title,
        company_name=employer.name,
        location_raw=job.location,
        description=job.description,
        posted_at_raw=job.posted_at,
        employment_type_raw=job.commitment or (str(job.employment_type) or None),
        workplace_type_raw=_workplace(job),
        salary_min=_decimal(job.salary_min),
        salary_max=_decimal(job.salary_max),
        salary_currency=job.salary_currency,
        salary_period_raw=str(job.salary_period) if job.salary_period else None,
        payload=payload,
    )
