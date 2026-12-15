"""Read `snapshot_metric` for the analyst: read-only, newest snapshot per week (SPEC-005 FR-42).

The agent package never imports the tables or an engine; it holds a `MetricSource`. This adapter
lives in the CLI layer (so neither storage nor the snapshot path imports agent code) and gives it
the rows. A suppressed row is returned without value or count even
if the row held them (T-63).
"""

from __future__ import annotations

from sqlalchemy import Engine, func, select

from odyssean.agents.analyst.source import MetricCell, hide_suppressed
from odyssean.storage.tables import snapshot, snapshot_metric


class SnapshotMetricSource:
    """`MetricSource` over the `snapshot` and `snapshot_metric` tables."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def weeks(self) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(snapshot.c.week).distinct().order_by(snapshot.c.week))
            return [str(row[0]) for row in rows]

    def cells(self, week: str) -> list[MetricCell]:
        newest = (
            select(func.max(snapshot.c.snapshot_id))
            .where(snapshot.c.week == week)
            .scalar_subquery()
        )
        query = (
            select(snapshot_metric)
            .where(snapshot_metric.c.snapshot_id == newest)
            .order_by(snapshot_metric.c.id)
        )
        with self._engine.connect() as conn:
            return [
                hide_suppressed(
                    MetricCell(
                        week=week,
                        metric=row["metric"],
                        dimension=row["dimension"],
                        key=row["key"],
                        dimension2=row["dimension2"],
                        key2=row["key2"],
                        value=row["value"],
                        n=row["n"],
                        suppressed=bool(row["suppressed"]),
                    )
                )
                for row in conn.execute(query).mappings()
            ]
