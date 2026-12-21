"""Store a built snapshot's aggregates so they can be queried over time (SPEC-004 FR-9).

`flatten` turns the typed, aggregates-only `SnapshotData` into metric rows; it can only carry what
the model carries, so a suppressed cell has no value and no count to store: it is written with
`suppressed = true` and NULLs and is never published (ADR-0010). `record_snapshot` writes one
`snapshot` row and its metrics in the caller's transaction.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, insert, select

from odyssean.snapshot.models import (
    Breakdown,
    SalaryStat,
    ShareFigure,
    SnapshotData,
    SourceFigures,
)
from odyssean.storage.tables import snapshot, snapshot_metric

COMBINED = "combined"
ROLLING = "rolling_combined"


@dataclass(frozen=True)
class MetricRow:
    """One cell of the weekly aggregates."""

    metric: str
    value: float | None
    n: int | None
    suppressed: bool
    dimension: str | None = None
    key: str | None = None
    dimension2: str | None = None
    key2: str | None = None


def _count(metric: str, n: int | None, **at: str | None) -> MetricRow:
    return MetricRow(metric, None, n, n is None, **at)


def _breakdown(breakdown: Breakdown) -> list[MetricRow]:
    rows = [
        MetricRow(
            "breakdown_total",
            None,
            breakdown.total,
            breakdown.total_suppressed,
            dimension=breakdown.name,
        )
    ]
    rows.extend(
        MetricRow(
            "breakdown_cell",
            cell.share,
            cell.n,
            cell.suppressed,
            dimension=breakdown.name,
            key=cell.label,
        )
        for cell in breakdown.cells
    )
    return rows


def _salary(
    stat: SalaryStat, group: str | None = None, dimension: str = "group"
) -> list[MetricRow]:
    key = group or stat.group
    figures = (("salary_p25", stat.p25), ("salary_median", stat.median), ("salary_p75", stat.p75))
    return [
        MetricRow(metric, value, stat.n, stat.suppressed, dimension=dimension, key=key)
        for metric, value in figures
    ]


def _salary_cuts(data: SnapshotData) -> list[MetricRow]:
    cuts = (
        ("seniority", data.salary_seniority),
        ("work_model", data.salary_work_model),
        ("location", data.salary_location),
    )
    return [row for name, stats in cuts for stat in stats for row in _salary(stat, dimension=name)]


def _share(figure: ShareFigure) -> MetricRow:
    return MetricRow(
        "sponsorship_share",
        figure.share,
        figure.n_known,
        figure.suppressed,
        dimension="measure",
        key=figure.name,
    )


def _source(figures: SourceFigures) -> list[MetricRow]:
    return [
        MetricRow(
            "source_postings",
            figures.mix_share,
            figures.n,
            figures.suppressed,
            dimension="source",
            key=figures.source_id,
        ),
        *(
            MetricRow(
                row.metric,
                row.value,
                row.n,
                row.suppressed,
                dimension="source",
                key=figures.source_id,
            )
            for row in _salary(figures.salary, group=figures.source_id)
        ),
    ]


def _totals(data: SnapshotData) -> list[MetricRow]:
    return [
        _count("open_roles", data.n_postings),
        _count("open_roles_prev_week", data.n_postings_prev_week),
        _count("new_postings", data.n_new),
        _count("new_postings_prev_week", data.n_new_prev_week),
    ]


def _series(data: SnapshotData) -> list[MetricRow]:
    rows = [
        _count(
            "weekly_postings", p.n, dimension="source", key=COMBINED, dimension2="week", key2=p.week
        )
        for p in data.combined_series
    ]
    for series in data.source_series:
        rows.extend(
            _count(
                "weekly_postings",
                p.n,
                dimension="source",
                key=series.source_id,
                dimension2="week",
                key2=p.week,
            )
            for p in series.points
        )
    return rows


def _movers(data: SnapshotData) -> list[MetricRow]:
    return [
        MetricRow(
            "skill_mover_delta_pp",
            m.delta_share_pp,
            m.n_this_week,
            False,
            dimension="skill",
            key=m.label,
            dimension2="direction",
            key2=m.direction,
        )
        for m in (*data.rising_skills, *data.cooling_skills)
    ]


def flatten(data: SnapshotData) -> list[MetricRow]:
    """Every published figure of the snapshot as metric rows (suppressed ones without values)."""
    rows = _totals(data)
    for breakdown in (
        data.role_family,
        data.seniority,
        data.work_model,
        data.location,
        data.top_skills,
    ):
        rows.extend(_breakdown(breakdown))
    for stat in data.salary:
        rows.extend(_salary(stat))
    if data.salary_rolling is not None:
        rows.extend(_salary(data.salary_rolling, group=ROLLING))
    rows.extend(_salary_cuts(data))
    rows.extend(_share(f) for f in (data.sponsorship_licensed, data.sponsorship_offered))
    rows.extend(
        MetricRow("company_postings", None, c.n, False, dimension="company", key=c.name)
        for c in data.top_companies
    )
    for figures in data.sources:
        rows.extend(_source(figures))
    rows.extend(_series(data))
    rows.extend(_movers(data))
    return [_hide_suppressed(row) for row in rows]


def _hide_suppressed(row: MetricRow) -> MetricRow:
    """A suppressed cell keeps no value and no count, whatever the model held beside it."""
    return replace(row, value=None, n=None) if row.suppressed else row


def record_snapshot(
    conn: Connection,
    data: SnapshotData,
    *,
    run_id: str | None,
    built_at: datetime,
    params: dict[str, Any],
) -> int:
    """Write the `snapshot` row and its metrics; returns the snapshot id.

    Idempotent per `(week, run_id)`: re-running the snapshot step of a run replaces its earlier
    rows instead of duplicating them.
    """
    if run_id is not None:
        previous = select(snapshot.c.snapshot_id).where(
            snapshot.c.week == data.week, snapshot.c.run_id == run_id
        )
        conn.execute(delete(snapshot_metric).where(snapshot_metric.c.snapshot_id.in_(previous)))
        conn.execute(
            delete(snapshot).where(snapshot.c.week == data.week, snapshot.c.run_id == run_id)
        )
    key = conn.execute(
        insert(snapshot).values(week=data.week, run_id=run_id, built_at=built_at, params=params)
    ).inserted_primary_key
    if key is None:
        raise RuntimeError("snapshot insert returned no primary key")
    snapshot_id = int(key[0])
    rows = [{"snapshot_id": snapshot_id, **asdict(row)} for row in flatten(data)]
    if rows:
        conn.execute(insert(snapshot_metric), rows)
    return snapshot_id
