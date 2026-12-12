"""Curated-layer rows for the snapshot, and ISO-week arithmetic.

Only the columns the aggregates need are read: never `description_text`, titles, URLs or ids
(FR-37). `PostingRow` is internal to the build and is never serialised.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import Connection, func, select

from atalanta.storage.tables import job, job_enrichment

_ISO_WEEK: Final = re.compile(r"^(\d{4})-W(\d{2})$")
LONDON: Final = "London"
REST_OF_UK: Final = "Rest of UK"
NOT_UK: Final = "Outside UK or unknown"


def parse_week(week: str) -> date:
    """Monday of an ISO week such as `2026-W50`."""
    match = _ISO_WEEK.match(week)
    if match is None:
        raise ValueError(f"not an ISO week (expected YYYY-Www): {week!r}")
    try:
        return date.fromisocalendar(int(match[1]), int(match[2]), 1)
    except ValueError as exc:
        raise ValueError(f"not a valid ISO week: {week!r}") from exc


def week_label(day: date) -> str:
    year, number, _ = day.isocalendar()
    return f"{year}-W{number:02d}"


def week_offset(current_monday: date, day: date) -> int:
    """Whole weeks before the current week (0 = current, 1 = previous, negative = after)."""
    return (current_monday - (day - timedelta(days=day.weekday()))).days // 7


@dataclass(frozen=True)
class PostingRow:
    """One canonical posting reduced to what the aggregates read."""

    source: str
    company_norm: str
    company_name: str
    is_agency: bool
    role_family: str
    seniority: str
    work_model: str
    location: str  # London, Rest of UK or Outside UK or unknown
    skills: frozenset[str]
    salary_gbp: float | None  # midpoint of the annual range
    licensed_sponsor: bool | None
    offers_sponsorship: bool | None
    week_offset: int


def location_group(city: str | None, region: str | None, country: str | None) -> str:
    if city == LONDON or region == LONDON:
        return LONDON
    return REST_OF_UK if country == "GB" else NOT_UK


def salary_midpoint(low: object, high: object) -> float | None:
    figures = [float(str(v)) for v in (low, high) if v is not None]
    return sum(figures) / len(figures) if figures else None


def _skill_labels(raw: object) -> frozenset[str]:
    if not isinstance(raw, list):
        return frozenset()
    labels = (item.get("label") for item in raw if isinstance(item, dict))
    return frozenset(label for label in labels if isinstance(label, str))


def _utc(day: date, *, end: bool = False) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(days=1 if end else 0)


def load_rows(
    conn: Connection, *, current_monday: date, weeks: int, sources: Collection[str]
) -> list[PostingRow]:
    """Canonical postings from `weeks` weeks ending with the current one, for `sources` only.

    A posting belongs to the week of `posted_at`, or of `first_seen_at` when it has none.
    """
    start = current_monday - timedelta(weeks=weeks - 1)
    stamp = func.coalesce(job.c.posted_at, job.c.first_seen_at)
    query = (
        select(
            job.c.source,
            job.c.company_norm,
            job.c.company_name,
            job.c.city,
            job.c.region,
            job.c.country,
            job_enrichment.c.role_family,
            job_enrichment.c.seniority,
            job_enrichment.c.work_model,
            job_enrichment.c.skills,
            job_enrichment.c.salary_annual_gbp_min,
            job_enrichment.c.salary_annual_gbp_max,
            job_enrichment.c.employer_is_licensed_sponsor,
            job_enrichment.c.offers_sponsorship,
            job_enrichment.c.is_agency,
            stamp.label("stamp"),
        )
        .select_from(job.join(job_enrichment, job_enrichment.c.job_id == job.c.job_id))
        .where(
            job.c.is_canonical.is_(True),
            job.c.source.in_(sorted(sources)),
            stamp >= _utc(start),
            stamp < _utc(current_monday + timedelta(days=7)),
        )
        .order_by(job.c.job_id)
    )
    return [_to_row(r, current_monday) for r in conn.execute(query)]


def _to_row(r: Any, current_monday: date) -> PostingRow:
    stamp: datetime = r.stamp
    return PostingRow(
        source=r.source,
        company_norm=r.company_norm,
        company_name=r.company_name,
        is_agency=bool(r.is_agency),
        role_family=r.role_family,
        seniority=r.seniority,
        work_model=r.work_model,
        location=location_group(r.city, r.region, r.country),
        skills=_skill_labels(r.skills),
        salary_gbp=salary_midpoint(r.salary_annual_gbp_min, r.salary_annual_gbp_max),
        licensed_sponsor=r.employer_is_licensed_sponsor,
        offers_sponsorship=r.offers_sponsorship,
        week_offset=week_offset(current_monday, stamp.date()),
    )


def count_rows_by_source(conn: Connection, *, current_monday: date) -> dict[str, int]:
    """Canonical postings per source in the report week, for every source in the database."""
    stamp = func.coalesce(job.c.posted_at, job.c.first_seen_at)
    query = (
        select(job.c.source, func.count())
        .select_from(job.join(job_enrichment, job_enrichment.c.job_id == job.c.job_id))
        .where(
            job.c.is_canonical.is_(True),
            stamp >= _utc(current_monday),
            stamp < _utc(current_monday + timedelta(days=7)),
        )
        .group_by(job.c.source)
    )
    return {source: int(n) for source, n in conn.execute(query)}
