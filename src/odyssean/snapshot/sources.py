"""Per-source figures and weekly series next to the combined ones (FR-44, R-04).

Source mix is a selection-bias problem: when one board dominates, the combined figure follows it.
Showing each source's count, salary and weekly volume beside the combined figure makes that
visible. Every number passes the same small-cell rules; the mix shares are suppressed
complementarily like any breakdown.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

from odyssean.snapshot.models import SourceFigures, SourceSeries, WeekPoint
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.rows import PostingRow, parse_week, week_label
from odyssean.snapshot.salary import salary_stat
from odyssean.snapshot.suppression import suppress_breakdown


def source_figures(rows: Sequence[PostingRow], params: SnapshotParams) -> tuple[SourceFigures, ...]:
    """This week's count, mix share and salary per source."""
    this = [r for r in rows if r.week_offset == 0]
    counts: dict[str, int] = {}
    for row in this:
        counts[row.source] = counts.get(row.source, 0) + 1
    if not counts:
        return ()
    cells = suppress_breakdown(counts, min_cell=params.min_cell).cells
    total = len(this)
    return tuple(
        SourceFigures(
            source_id=c.label,
            display_name=params.source_names.get(c.label, c.label),
            n=c.n,
            mix_share=None if c.n is None else c.n / total,
            suppressed=c.suppressed,
            salary=salary_stat(
                params.source_names.get(c.label, c.label),
                [r for r in this if r.source == c.label],
                params.min_cell.value,
                f"{params.week}:source:{c.label}",
            ),
        )
        for c in cells
    )


def _points(
    rows: Sequence[PostingRow], weeks: Sequence[tuple[int, str]], minimum: int
) -> tuple[WeekPoint, ...]:
    counts: dict[int, int] = {}
    for row in rows:
        counts[row.week_offset] = counts.get(row.week_offset, 0) + 1
    return tuple(
        WeekPoint(week=label, n=n if (n := counts.get(offset, 0)) >= minimum else None)
        for offset, label in weeks
    )


def weekly_series(
    rows: Sequence[PostingRow], params: SnapshotParams
) -> tuple[tuple[SourceSeries, ...], tuple[WeekPoint, ...]]:
    """Weekly posting counts per source and combined, oldest week first."""
    monday = parse_week(params.week)
    weeks = [
        (offset, week_label(monday - timedelta(weeks=offset)))
        for offset in range(params.trend_weeks - 1, -1, -1)
    ]
    minimum = params.min_cell.value
    per_source = tuple(
        SourceSeries(
            source_id=s, points=_points([r for r in rows if r.source == s], weeks, minimum)
        )
        for s in sorted({r.source for r in rows})
    )
    return per_source, _points(rows, weeks, minimum) if rows else ()
