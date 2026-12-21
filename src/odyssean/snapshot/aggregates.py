"""Weekly aggregates (FR-37): counts, shares, intervals and week-over-week deltas.

Everything here is a pure function of `PostingRow`s, so the build is reproducible (FR-43).
Every published count passes through the small-cell rules of `suppression` (FR-38). Shares carry
Wilson intervals and medians a seeded bootstrap interval (R-04). Cross-tabulations are
deliberately not produced, because `suppress_breakdown` covers one-dimensional breakdowns only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Final

from odyssean.domain.role_scope import RoleScope, stored_family_in_scope
from odyssean.snapshot.models import (
    Breakdown,
    Cell,
    CompanyCount,
    Interval,
    SalaryStat,
    ShareFigure,
    SkillMover,
    SnapshotData,
)
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.rows import PostingRow, parse_week
from odyssean.snapshot.salary import COMBINED, salary_stat
from odyssean.snapshot.sources import source_figures, weekly_series
from odyssean.snapshot.stats import wilson_interval
from odyssean.snapshot.suppression import (
    MinCell,
    SuppressedCell,
    suppress_breakdown,
)
from odyssean.snapshot.trends import build_trends

PP: Final = 100.0


def interval(successes: int, n: int) -> Interval | None:
    bounds = wilson_interval(successes, n)
    return None if bounds is None else Interval(low=bounds[0], high=bounds[1])


def _cell(
    cell: SuppressedCell, n_total: int, prev: Mapping[str, int], prev_total: int, minimum: int
) -> Cell:
    if cell.suppressed or cell.n is None:
        return Cell(
            label=cell.label,
            n=None,
            share=None,
            share_interval=None,
            delta_share_pp=None,
            suppressed=True,
            reason=cell.reason,
        )
    share = cell.n / n_total
    before = prev.get(cell.label, 0)
    delta = (
        (share - before / prev_total) * PP if before >= minimum and prev_total >= minimum else None
    )
    return Cell(
        label=cell.label,
        n=cell.n,
        share=share,
        share_interval=interval(cell.n, n_total),
        delta_share_pp=delta,
        suppressed=False,
    )


def breakdown(
    name: str,
    this: Mapping[str, int],
    prev: Mapping[str, int],
    *,
    n_this: int,
    n_prev: int,
    min_cell: MinCell,
    total_published: bool = True,
) -> Breakdown:
    """A suppressed breakdown with shares, intervals and deltas against the previous week."""
    result = suppress_breakdown(this, min_cell=min_cell, total_published=total_published)
    cells = tuple(_cell(c, n_this, prev, n_prev, min_cell.value) for c in result.cells)
    return Breakdown(
        name=name, total=result.total, total_suppressed=result.total_suppressed, cells=cells
    )


def _count(rows: Iterable[PostingRow], key: Callable[[PostingRow], str]) -> Counter[str]:
    return Counter(key(r) for r in rows)


def _skill_counts(rows: Iterable[PostingRow]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for row in rows:
        counts.update(row.skills)
    return counts


def _salaries(rows: Sequence[PostingRow], week: str, min_cell: int) -> tuple[SalaryStat, ...]:
    families = sorted({r.role_family for r in rows})
    stats = [salary_stat(COMBINED, rows, min_cell, f"{week}:all")]
    stats += [
        salary_stat(f, [r for r in rows if r.role_family == f], min_cell, f"{week}:{f}")
        for f in families
    ]
    return tuple(stats)


def _withheld(stat: SalaryStat) -> SalaryStat:
    hidden = {"suppressed": True, "p25": None, "median": None, "p75": None, "median_interval": None}
    return stat.model_copy(update=hidden)


def _salaries_by(
    rows: Sequence[PostingRow], dimension: str, week: str, min_cell: MinCell
) -> tuple[SalaryStat, ...]:
    """Pay per value of one dimension (never two at once), under the cell rules (FR-38).

    The groups' sample sizes add up to the published number of postings with pay, so when one
    group alone is under the minimum a second is withheld, as in any breakdown.
    """
    groups: dict[str, list[PostingRow]] = {}
    for row in rows:
        groups.setdefault(getattr(row, dimension), []).append(row)
    with_pay = {g: sum(1 for r in rs if r.salary_gbp is not None) for g, rs in groups.items()}
    cells = suppress_breakdown({g: n for g, n in with_pay.items() if n}, min_cell=min_cell).cells
    hidden = {c.label for c in cells if c.suppressed}
    stats = (
        salary_stat(g, groups[g], min_cell.value, f"{week}:{dimension}:{g}") for g in sorted(groups)
    )
    return tuple(_withheld(s) if s.group in hidden else s for s in stats)


def _share_figure(name: str, flags: Sequence[bool | None], min_cell: int) -> ShareFigure:
    known = [f for f in flags if f is not None]
    yes = sum(1 for f in known if f)
    if len(known) < min_cell:
        return ShareFigure(
            name=name,
            n_known=len(known),
            n_yes=None,
            share=None,
            share_interval=None,
            suppressed=True,
        )
    return ShareFigure(
        name=name,
        n_known=len(known),
        n_yes=yes,
        share=yes / len(known),
        share_interval=interval(yes, len(known)),
        suppressed=False,
    )


def _movers(
    this: Counter[str], prev: Counter[str], n_this: int, n_prev: int, params: SnapshotParams
) -> tuple[tuple[SkillMover, ...], tuple[SkillMover, ...]]:
    minimum = params.min_cell.value
    if n_this < minimum or n_prev < minimum:
        return (), ()
    movers = []
    for label in sorted(this.keys() & prev.keys()):
        a, b = this[label], prev[label]
        if a < minimum or b < minimum:
            continue
        ia, ib = interval(a, n_this), interval(b, n_prev)
        overlap = ia is not None and ib is not None and ia.low <= ib.high and ib.low <= ia.high
        delta = (a / n_this - b / n_prev) * PP
        movers.append(
            SkillMover(
                label=label,
                direction="rising" if delta > 0 else "cooling",
                n_this_week=a,
                n_prev_week=b,
                share_this_week=a / n_this,
                share_prev_week=b / n_prev,
                delta_share_pp=delta,
                intervals_overlap=overlap,
            )
        )
    rising = sorted((m for m in movers if m.delta_share_pp > 0), key=lambda m: -m.delta_share_pp)
    cooling = sorted((m for m in movers if m.delta_share_pp < 0), key=lambda m: m.delta_share_pp)
    return tuple(rising[: params.movers]), tuple(cooling[: params.movers])


def _companies(rows: Sequence[PostingRow], params: SnapshotParams) -> tuple[CompanyCount, ...]:
    """Postings per company at or above the minimum; recruitment agencies are left out."""
    direct = [r for r in rows if not r.is_agency]
    counts = Counter(r.company_norm for r in direct)
    names: dict[str, Counter[str]] = {}
    for r in direct:
        names.setdefault(r.company_norm, Counter())[r.company_name] += 1
    listed = [
        CompanyCount(name=min(names[k], key=lambda x: (-names[k][x], x)), n=n)
        for k, n in counts.items()
        if n >= params.min_cell.value
    ]
    listed.sort(key=lambda c: (-c.n, c.name))
    return tuple(listed[: params.top_companies])


def _count_new(rows: Sequence[PostingRow], minimum: int) -> int | None:
    """Postings that first appeared in the week; None under the cell rule."""
    new = sum(1 for r in rows if r.is_new)
    return new if new >= minimum else None


def _once(rows: Sequence[PostingRow]) -> list[PostingRow]:
    """Each posting once (its latest week), however many weeks it was open."""
    seen: set[int] = set()
    kept: list[PostingRow] = []
    for row in sorted(rows, key=lambda r: r.week_offset):
        if row.posting_index is None or row.posting_index not in seen:
            kept.append(row)
            if row.posting_index is not None:
                seen.add(row.posting_index)
    return kept


def _top(counts: Counter[str], limit: int) -> dict[str, int]:
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return dict(ranked[:limit])


def build_core(rows: Sequence[PostingRow], params: SnapshotParams) -> SnapshotData:
    """Everything except per-source figures and trends (see `build_snapshot_data`)."""
    monday = parse_week(params.week)
    this = [r for r in rows if r.week_offset == 0]
    prev = [r for r in rows if r.week_offset == 1]

    def dim(name: str, key: Callable[[PostingRow], str]) -> Breakdown:
        return breakdown(
            name,
            _count(this, key),
            _count(prev, key),
            n_this=len(this),
            n_prev=len(prev),
            min_cell=params.min_cell,
        )

    skills_now, skills_before = _skill_counts(this), _skill_counts(prev)
    rising, cooling = _movers(skills_now, skills_before, len(this), len(prev), params)
    minimum = params.min_cell.value
    return SnapshotData(
        week=params.week,
        week_start=monday,
        week_end=monday + timedelta(days=6),
        n_postings=len(this) if len(this) >= minimum else None,
        n_postings_prev_week=len(prev) if len(prev) >= minimum else None,
        n_new=_count_new(this, minimum),
        n_new_prev_week=_count_new(prev, minimum),
        min_cell=minimum,
        min_cell_override=params.min_cell.override_used,
        role_family=dim("role_family", lambda r: r.role_family),
        seniority=dim("seniority", lambda r: r.seniority),
        work_model=dim("work_model", lambda r: r.work_model),
        location=dim("location", lambda r: r.location),
        top_skills=breakdown(
            "top_skills",
            _top(skills_now, params.top_skills),
            skills_before,
            n_this=len(this),
            n_prev=len(prev),
            min_cell=params.min_cell,
            total_published=False,
        ),
        rising_skills=rising,
        cooling_skills=cooling,
        salary=_salaries(this, params.week, minimum),
        salary_seniority=_salaries_by(this, "seniority", params.week, params.min_cell),
        salary_work_model=_salaries_by(this, "work_model", params.week, params.min_cell),
        salary_location=_salaries_by(this, "location", params.week, params.min_cell),
        sponsorship_licensed=_share_figure(
            "licensed_sponsor", [r.licensed_sponsor for r in this], minimum
        ),
        sponsorship_offered=_share_figure(
            "offers_sponsorship", [r.offers_sponsorship for r in this], minimum
        ),
        top_companies=_companies(this, params),
        role_scope=params.role_scope,
    )


def scoped_rows(rows: Sequence[PostingRow], scope: RoleScope) -> Sequence[PostingRow]:
    """Rows with the role family as `scope` reads it (SPEC-006 FR-22, A4).

    Under `ai_ml` an IT family counts as `other`, as it did before the classifier was widened,
    so the historical role-family series is unchanged.
    """
    if scope is RoleScope.IT:
        return rows
    return [replace(r, role_family=stored_family_in_scope(r.role_family, scope)) for r in rows]


def build_snapshot_data(rows: Sequence[PostingRow], params: SnapshotParams) -> SnapshotData:
    """The full `SnapshotData` for one week from the (already gated) rows of the trend window."""
    rows = scoped_rows(rows, params.role_scope)
    core = build_core(rows, params)
    trends = build_trends(
        rows, week=params.week, trend_weeks=params.trend_weeks, min_cell=params.min_cell.value
    )
    per_source, combined = weekly_series(rows, params)
    return core.model_copy(
        update={
            "trends": trends,
            "sources": source_figures(rows, params),
            "source_series": per_source,
            "combined_series": combined,
            "salary_rolling": salary_stat(
                COMBINED, _once(rows), params.min_cell.value, f"{params.week}:rolling"
            ),
        }
    )
