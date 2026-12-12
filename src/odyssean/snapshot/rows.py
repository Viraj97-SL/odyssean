"""Curated-layer rows for the snapshot, and ISO-week arithmetic.

Only the columns the aggregates need are read: never `description_text`, titles, URLs or ids
(FR-37). `PostingRow` is internal to the build and is never serialised.

The base population is open roles (ADR-0008): a canonical posting yields one row for every ISO
week of the window in which it was live, so a row's `week_offset` is the week it is open in,
and `is_new` marks the week it first appeared.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import ColumnElement, Connection, and_, func, or_, select

from odyssean.storage.tables import job, job_enrichment

_ISO_WEEK: Final = re.compile(r"^(\d{4})-W(\d{2})$")
OPEN_GRACE: Final = timedelta(days=7)  # an unclosed posting stays live this long after last seen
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
    week_offset: int  # the ISO week this row is open in (0 = the report week)
    is_new: bool = True  # the posting first appeared in this week
    posting_index: int | None = None  # same value on every week of one posting; internal only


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


def _utc(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def open_week_offsets(
    first_seen: datetime,
    last_seen: datetime,
    closed_at: datetime | None,
    *,
    current_monday: date,
    weeks: int,
) -> list[int]:
    """Week offsets (oldest first) in which a posting was live at any point.

    Live from `first_seen` until `closed_at`; a posting never closed (search-window sources
    cannot close jobs, and a partial fetch closes nothing) is taken to be live until
    `OPEN_GRACE` after it was last seen. A week counts when the posting was first seen before
    the week ended and not closed before it started.
    """
    first, last = _aware(first_seen), _aware(last_seen)
    end = _aware(closed_at) if closed_at is not None else last + OPEN_GRACE
    offsets = []
    for offset in range(weeks - 1, -1, -1):
        monday = current_monday - timedelta(weeks=offset)
        if first < _utc(monday + timedelta(days=7)) and end >= _utc(monday):
            offsets.append(offset)
    return offsets


def _possibly_open_since(monday: date) -> ColumnElement[bool]:
    """Coarse SQL pre-filter; `open_week_offsets` decides exactly."""
    return or_(
        job.c.closed_at >= _utc(monday),
        and_(job.c.closed_at.is_(None), job.c.last_seen_at >= _utc(monday) - OPEN_GRACE),
    )


def load_rows(
    conn: Connection, *, current_monday: date, weeks: int, sources: Collection[str]
) -> list[PostingRow]:
    """Open-role rows for `weeks` weeks ending with the current one, for `sources` only.

    A posting contributes one row per week it was open (see `open_week_offsets`). It is new in
    the week of `posted_at` (or of `first_seen_at` when it has none) if it was open that week.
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
            job.c.first_seen_at,
            job.c.last_seen_at,
            job.c.closed_at,
        )
        .select_from(job.join(job_enrichment, job_enrichment.c.job_id == job.c.job_id))
        .where(
            job.c.is_canonical.is_(True),
            job.c.source.in_(sorted(sources)),
            job.c.first_seen_at < _utc(current_monday + timedelta(days=7)),
            _possibly_open_since(start),
        )
        .order_by(job.c.job_id)
    )
    rows: list[PostingRow] = []
    for index, r in enumerate(conn.execute(query)):
        rows.extend(_expand(r, index, current_monday, weeks))
    return rows


def _expand(r: Any, index: int, current_monday: date, weeks: int) -> list[PostingRow]:
    offsets = open_week_offsets(
        r.first_seen_at, r.last_seen_at, r.closed_at, current_monday=current_monday, weeks=weeks
    )
    born = week_offset(current_monday, _aware(r.stamp).date())
    return [_to_row(r, offset, offset == born, index) for offset in offsets]


def _to_row(r: Any, offset: int, is_new: bool, index: int) -> PostingRow:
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
        week_offset=offset,
        is_new=is_new,
        posting_index=index,
    )


def count_rows_by_source(conn: Connection, *, current_monday: date) -> dict[str, int]:
    """Open canonical postings per source in the report week, for every source in the database."""
    query = (
        select(job.c.source, job.c.first_seen_at, job.c.last_seen_at, job.c.closed_at)
        .select_from(job.join(job_enrichment, job_enrichment.c.job_id == job.c.job_id))
        .where(
            job.c.is_canonical.is_(True),
            job.c.first_seen_at < _utc(current_monday + timedelta(days=7)),
            _possibly_open_since(current_monday),
        )
    )
    counts: dict[str, int] = {}
    for source, first, last, closed in conn.execute(query):
        if open_week_offsets(first, last, closed, current_monday=current_monday, weeks=1):
            counts[source] = counts.get(source, 0) + 1
    return counts
