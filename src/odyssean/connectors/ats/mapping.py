"""Shared mapping from an `ats-scrapers` `Job` to `RawPosting` fields (FR-6, AC-6).

Structured vendor values are carried through untouched so enrichment can prefer them over text
(FR-24, FR-25): the salary range, currency and period, the workplace type (or `remote` when the
vendor only sets a remote flag), and the commitment label. Only a small, non-personal `payload`
is kept (department, team, requisition id, advertised places), never the library's `raw` blob.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Final

from ats_scrapers.models import Job

_REMOTE: Final = "remote"


def _decimal(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _workplace(job: Job) -> str | None:
    if job.workplace_type:
        return str(job.workplace_type)
    return _REMOTE if job.is_remote else None


def _payload(job: Job) -> dict[str, Any]:
    places = [place.label for place in job.locations or []]
    fields: dict[str, Any] = {
        "department": job.department,
        "team": job.team,
        "requisition_id": job.requisition_id,
        "locations": places,
        "country_iso": job.country_iso,
        "is_remote": job.is_remote,
        "salary_summary": job.salary_summary,
    }
    return {key: value for key, value in fields.items() if value not in (None, [], "")}


def job_fields(job: Job) -> dict[str, Any]:
    """Keyword arguments for `FetchContext.posting` that every ATS vendor shares."""
    return {
        "source_job_id": str(job.ats_id or job.global_id),
        "title": job.title,
        "source_url": str(job.url),
        "apply_url": str(job.apply_url) if job.apply_url else None,
        "location_raw": job.location,
        "description": job.description,
        "posted_at_raw": job.posted_at,
        "employment_type_raw": job.commitment or job.employment_type,
        "workplace_type_raw": _workplace(job),
        "salary_min": _decimal(job.salary_min),
        "salary_max": _decimal(job.salary_max),
        "salary_currency": job.salary_currency,
        "salary_period_raw": job.salary_period,
        "payload": _payload(job),
    }
