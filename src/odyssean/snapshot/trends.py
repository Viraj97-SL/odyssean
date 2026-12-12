"""Weekly trend series with a fixed-source-weight index and Mann-Kendall tests (R-04).

For each metric (posting volume, and each role family's share of postings) the build holds:
- the combined weekly series and a series per source;
- the fixed-source-weight index: per-source series averaged with weights fixed at each source's
  share of the whole trailing window, so a change in the source mix cannot move it;
- Mann-Kendall results for both, reported only when at least `MK_MIN_WEEKS` weeks have data.

`alert` follows R-04: significant over the window and at least two sources show the same
significant direction. A weekly value is None (not published) when its denominator or its
numerator is below the small-cell minimum, so a past week can never reveal a hidden cell.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import timedelta

from odyssean.snapshot.models import TrendSeries
from odyssean.snapshot.rows import PostingRow, parse_week, week_label
from odyssean.snapshot.stats import TrendResult, fixed_weight_index, mann_kendall

MIN_AGREEING_SOURCES = 2

Metric = Callable[[Sequence[PostingRow], int], float | None]


def _volume(rows: Sequence[PostingRow], minimum: int) -> float | None:
    return float(len(rows)) if len(rows) >= minimum else None


def _share_of(predicate: Callable[[PostingRow], bool]) -> Metric:
    def share(rows: Sequence[PostingRow], minimum: int) -> float | None:
        hits = sum(1 for r in rows if predicate(r))
        return hits / len(rows) if len(rows) >= minimum and hits >= minimum else None

    return share


def _is_family(family: str) -> Callable[[PostingRow], bool]:
    return lambda row: row.role_family == family


def _by_week(rows: Sequence[PostingRow]) -> dict[int, list[PostingRow]]:
    grouped: dict[int, list[PostingRow]] = defaultdict(list)
    for row in rows:
        grouped[row.week_offset].append(row)
    return grouped


def _series(
    rows_by_week: dict[int, list[PostingRow]], offsets: Sequence[int], metric: Metric, minimum: int
) -> list[float | None]:
    return [metric(rows_by_week.get(offset, []), minimum) for offset in offsets]


def _agreeing(per_source: dict[str, list[float | None]], combined: TrendResult | None) -> int:
    if combined is None or not combined.significant:
        return 0
    results = (mann_kendall(series) for series in per_source.values())
    return sum(1 for r in results if r and r.significant and r.direction == combined.direction)


def _trend(
    name: str,
    metric: Metric,
    rows: Sequence[PostingRow],
    offsets: Sequence[int],
    weeks: tuple[str, ...],
    *,
    minimum: int,
    fixed_weight: bool,
) -> TrendSeries:
    combined = _series(_by_week(rows), offsets, metric, minimum)
    sources = sorted({r.source for r in rows})
    per_source = {
        s: _series(_by_week([r for r in rows if r.source == s]), offsets, metric, minimum)
        for s in sources
    }
    base = {s: sum(1 for r in rows if r.source == s) for s in sources}
    fixed: list[float | None] = [None] * len(weeks)
    if fixed_weight:
        fixed = fixed_weight_index(per_source, base_counts=base)
    trend = mann_kendall(combined)
    fixed_trend = mann_kendall(fixed) if fixed_weight else None
    agreeing = _agreeing(per_source, trend)
    return TrendSeries(
        metric=name,
        weeks=weeks,
        values=tuple(combined),
        fixed_weight_values=tuple(fixed),
        trend=trend,
        fixed_weight_trend=fixed_trend,
        sources_agreeing=agreeing,
        alert=trend is not None and trend.significant and agreeing >= MIN_AGREEING_SOURCES,
    )


def build_trends(
    rows: Sequence[PostingRow], *, week: str, trend_weeks: int, min_cell: int
) -> tuple[TrendSeries, ...]:
    """Volume plus one share trend per role family seen in the window."""
    monday = parse_week(week)
    offsets = list(range(trend_weeks - 1, -1, -1))  # oldest first
    labels = tuple(week_label(monday - timedelta(weeks=o)) for o in offsets)
    out = [_trend("volume", _volume, rows, offsets, labels, minimum=min_cell, fixed_weight=False)]
    for family in sorted({r.role_family for r in rows}):
        metric = _share_of(_is_family(family))
        out.append(
            _trend(
                f"role_family_share:{family}",
                metric,
                rows,
                offsets,
                labels,
                minimum=min_cell,
                fixed_weight=True,
            )
        )
    return tuple(out)
