"""Where the analyst's figures come from: `snapshot_metric` rows behind a read-only protocol.

The tools hold a `MetricSource`, never a database handle (FR-42). A suppressed cell reaches the
tools without a value or a count whatever the underlying row held (T-63).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict


class MetricCell(BaseModel):
    """One `snapshot_metric` row of one week (suppressed rows carry no value and no count)."""

    model_config = ConfigDict(frozen=True)

    week: str
    metric: str
    dimension: str | None = None
    key: str | None = None
    dimension2: str | None = None
    key2: str | None = None
    value: float | None = None
    n: int | None = None
    suppressed: bool = False

    def identity(self) -> tuple[str, str, str, str, str, str]:
        """The cell's coordinates within a week."""
        return (
            self.week,
            self.metric,
            self.dimension or "",
            self.key or "",
            self.dimension2 or "",
            self.key2 or "",
        )


def hide_suppressed(cell: MetricCell) -> MetricCell:
    """A suppressed cell keeps no value and no count, whatever the row held."""
    if cell.suppressed and (cell.value is not None or cell.n is not None):
        return cell.model_copy(update={"value": None, "n": None})
    return cell


@runtime_checkable
class MetricSource(Protocol):
    """Read access to the weekly aggregates."""

    def weeks(self) -> list[str]: ...

    def cells(self, week: str) -> list[MetricCell]: ...


class StaticMetricSource:
    """A fixed set of cells (tests and the frozen regression set)."""

    def __init__(self, cells: Iterable[MetricCell]) -> None:
        self._by_week: dict[str, list[MetricCell]] = {}
        for cell in cells:
            self._by_week.setdefault(cell.week, []).append(hide_suppressed(cell))

    def weeks(self) -> list[str]:
        return sorted(self._by_week)

    def cells(self, week: str) -> list[MetricCell]:
        return list(self._by_week.get(week, []))
