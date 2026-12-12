"""Hard filters applied before ranking (FR-15).

Only canonical, open jobs with an enrichment row are candidates. Filters are user-visible rules,
never scoring features. A job the data cannot judge (no salary, unknown seniority, unknown
sponsorship) is kept and flagged rather than silently dropped. Each excluded job is counted once,
against the first filter it fails, in the fixed order of `FILTER_ORDER`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from sqlalchemy import Connection, select

from odyssean.domain.job import Seniority, WorkModel
from odyssean.profile.models import Preferences
from odyssean.storage.tables import job, job_enrichment

FILTER_ORDER: Final = (
    "location",
    "work_model",
    "salary",
    "seniority",
    "employment_type",
    "sponsorship",
)
_SENIORITY_ORDER: Final = (
    Seniority.INTERN,
    Seniority.JUNIOR,
    Seniority.MID,
    Seniority.SENIOR,
    Seniority.LEAD_PLUS,
)


@dataclass(frozen=True)
class HardFilters:
    """What the user asked for; an empty field means no filter on that dimension."""

    locations: tuple[str, ...] = ()
    work_models: tuple[WorkModel, ...] = ()
    salary_floor_gbp: int | None = None
    seniority_min: Seniority | None = None
    seniority_max: Seniority | None = None
    employment_types: tuple[str, ...] = ()
    needs_sponsorship: bool | None = None


@dataclass(frozen=True)
class FilterResult:
    """Kept job ids (sorted), excluded counts per filter, flags, and the rules applied."""

    kept_ids: tuple[str, ...]
    excluded: dict[str, int]
    flags: dict[str, tuple[str, ...]]
    considered: int
    applied: tuple[str, ...]


@dataclass(frozen=True)
class _Row:
    job_id: str
    place: str
    employment_type: str | None
    work_model: str
    seniority: str
    salary_min: Decimal | None
    salary_max: Decimal | None
    offers_sponsorship: bool | None
    licensed: bool | None
    citizens_only: bool | None


def filters_from_preferences(
    preferences: Preferences, *, employment_types: tuple[str, ...] = ()
) -> HardFilters:
    return HardFilters(
        locations=tuple(preferences.locations),
        work_models=tuple(preferences.work_models),
        salary_floor_gbp=preferences.salary_floor_gbp,
        seniority_min=preferences.seniority_min,
        seniority_max=preferences.seniority_max,
        employment_types=employment_types,
        needs_sponsorship=preferences.needs_sponsorship,
    )


def _rank(value: str) -> int | None:
    try:
        return _SENIORITY_ORDER.index(Seniority(value))
    except ValueError:
        return None  # unknown (or unrecognised): not comparable


def _location_ok(row: _Row, f: HardFilters) -> bool:
    if not f.locations or row.work_model == WorkModel.REMOTE:
        return True
    return any(wanted.casefold() in row.place for wanted in f.locations)


def _work_model_ok(row: _Row, f: HardFilters) -> bool:
    return (
        not f.work_models
        or row.work_model == WorkModel.UNKNOWN
        or row.work_model in {m.value for m in f.work_models}
    )


def _salary_ok(row: _Row, f: HardFilters) -> bool:
    if f.salary_floor_gbp is None:
        return True
    top = row.salary_max if row.salary_max is not None else row.salary_min
    return top is None or top >= f.salary_floor_gbp


def _seniority_ok(row: _Row, f: HardFilters) -> bool:
    rank = _rank(row.seniority)
    if rank is None:
        return True
    low = _rank(f.seniority_min.value) if f.seniority_min else None
    high = _rank(f.seniority_max.value) if f.seniority_max else None
    return (low is None or rank >= low) and (high is None or rank <= high)


def _employment_ok(row: _Row, f: HardFilters) -> bool:
    return (
        not f.employment_types
        or row.employment_type in (None, "unknown")
        or row.employment_type in f.employment_types
    )


def _sponsorship_ok(row: _Row, f: HardFilters) -> bool:
    if not f.needs_sponsorship:
        return True
    if row.citizens_only or row.offers_sponsorship is False:
        return False
    return not (row.licensed is False and row.offers_sponsorship is not True)


_CHECKS: Final[dict[str, Callable[[_Row, HardFilters], bool]]] = {
    "location": _location_ok,
    "work_model": _work_model_ok,
    "salary": _salary_ok,
    "seniority": _seniority_ok,
    "employment_type": _employment_ok,
    "sponsorship": _sponsorship_ok,
}


def _flags(row: _Row, f: HardFilters) -> tuple[str, ...]:
    flags = []
    if f.salary_floor_gbp is not None and row.salary_min is None and row.salary_max is None:
        flags.append("no_salary")
    if (f.seniority_min or f.seniority_max) and _rank(row.seniority) is None:
        flags.append("seniority_unknown")
    if f.needs_sponsorship and row.offers_sponsorship is None and row.licensed is not True:
        flags.append("sponsorship_unknown")
    return tuple(flags)


def describe(f: HardFilters) -> tuple[str, ...]:
    """The rules in force, as shown with every result set (FR-15)."""
    lines = []
    if f.locations:
        lines.append("location: " + ", ".join(f.locations) + " (remote jobs exempt)")
    if f.work_models:
        lines.append("work model: " + ", ".join(m.value for m in f.work_models))
    if f.salary_floor_gbp is not None:
        lines.append(f"salary floor: {f.salary_floor_gbp} GBP a year (no-salary jobs kept)")
    if f.seniority_min or f.seniority_max:
        low = f.seniority_min.value if f.seniority_min else "any"
        high = f.seniority_max.value if f.seniority_max else "any"
        lines.append(f"seniority: {low} to {high}")
    if f.employment_types:
        lines.append("employment type: " + ", ".join(f.employment_types))
    if f.needs_sponsorship:
        lines.append("visa sponsorship needed")
    return tuple(lines)


def _rows(conn: Connection) -> list[_Row]:
    query = (
        select(
            job.c.job_id,
            job.c.city,
            job.c.region,
            job.c.location_raw,
            job.c.employment_type,
            job_enrichment.c.work_model,
            job_enrichment.c.seniority,
            job_enrichment.c.salary_annual_gbp_min,
            job_enrichment.c.salary_annual_gbp_max,
            job_enrichment.c.offers_sponsorship,
            job_enrichment.c.employer_is_licensed_sponsor,
            job_enrichment.c.citizens_only,
        )
        .select_from(job.join(job_enrichment, job_enrichment.c.job_id == job.c.job_id))
        .where(job.c.is_canonical.is_(True), job.c.closed_at.is_(None))
        .order_by(job.c.job_id)
    )
    return [
        _Row(
            job_id=r.job_id,
            place=" ".join(p for p in (r.city, r.region, r.location_raw) if p).casefold(),
            employment_type=r.employment_type,
            work_model=r.work_model,
            seniority=r.seniority,
            salary_min=r.salary_annual_gbp_min,
            salary_max=r.salary_annual_gbp_max,
            offers_sponsorship=r.offers_sponsorship,
            licensed=r.employer_is_licensed_sponsor,
            citizens_only=r.citizens_only,
        )
        for r in conn.execute(query)
    ]


def apply_filters(conn: Connection, filters: HardFilters) -> FilterResult:
    """Read candidates (canonical, open, enriched) and apply `filters` in `FILTER_ORDER`."""
    rows = _rows(conn)
    kept: list[str] = []
    excluded: dict[str, int] = {}
    flags: dict[str, tuple[str, ...]] = {}
    for row in rows:
        failed = next((n for n in FILTER_ORDER if not _CHECKS[n](row, filters)), None)
        if failed is not None:
            excluded[failed] = excluded.get(failed, 0) + 1
            continue
        kept.append(row.job_id)
        if row_flags := _flags(row, filters):
            flags[row.job_id] = row_flags
    return FilterResult(tuple(kept), excluded, flags, len(rows), describe(filters))
