"""Small-cell suppression (FR-38).

Rules:
- A cell with n below the minimum is replaced by the "suppressed" marker.
- If a total is published and exactly one cell is suppressed, the smallest visible cell is
  suppressed too (complementary suppression), so the hidden value cannot be derived by
  subtraction. A lone small cell hides the total as well.
- The minimum cannot go below 20 without an explicit override that the manifest records.
- Medians and percentiles are shown only when their sample size meets the minimum.

Scope: one-dimensional breakdowns that sum to a total. Cross-tabulations need their own
complementary rule and are not covered here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

SUPPRESSED: Final = "suppressed"
DEFAULT_MIN_CELL: Final = 20

SuppressionReason = Literal["small", "complementary"]


class MinCellError(ValueError):
    """The requested minimum cell size is not allowed."""


@dataclass(frozen=True)
class MinCell:
    """A resolved threshold and whether lowering it needed the explicit override."""

    value: int
    override_used: bool = False


def resolve_min_cell(requested: int | None, *, override: bool = False) -> MinCell:
    """Validate a requested threshold; values below 20 need `override=True` and are recorded."""
    if requested is None:
        return MinCell(DEFAULT_MIN_CELL)
    if requested < 1:
        raise MinCellError("min cell size must be at least 1")
    if requested >= DEFAULT_MIN_CELL:
        return MinCell(requested)
    if not override:
        raise MinCellError(
            f"min cell size {requested} is below {DEFAULT_MIN_CELL}; "
            "an explicit override is required"
        )
    return MinCell(requested, override_used=True)


class SuppressedCell(BaseModel):
    """One published cell: the count, or the suppressed marker."""

    model_config = ConfigDict(frozen=True)

    label: str
    n: int | None
    suppressed: bool
    reason: SuppressionReason | None = None

    @property
    def display(self) -> str:
        return SUPPRESSED if self.suppressed else str(self.n)


class SuppressionResult(BaseModel):
    """A suppressed breakdown plus what the manifest must record."""

    model_config = ConfigDict(frozen=True)

    cells: tuple[SuppressedCell, ...]
    total: int | None
    total_suppressed: bool
    min_cell: int
    min_cell_override: bool

    def manifest(self) -> dict[str, int | bool]:
        """Facts for the snapshot manifest (FR-43): threshold, override, suppression counts."""
        return {
            "min_cell": self.min_cell,
            "min_cell_override": self.min_cell_override,
            "primary_suppressed": sum(1 for c in self.cells if c.reason == "small"),
            "complementary_suppressed": sum(1 for c in self.cells if c.reason == "complementary"),
            "total_suppressed": self.total_suppressed,
        }


def _smallest_visible(counts: Mapping[str, int], hidden: set[str]) -> str:
    """Smallest visible cell, ties broken by label. Callers guarantee one exists."""
    return min((n, label) for label, n in counts.items() if label not in hidden)[1]


def suppress_breakdown(
    counts: Mapping[str, int],
    *,
    min_cell: int | MinCell = DEFAULT_MIN_CELL,
    total_published: bool = True,
) -> SuppressionResult:
    """Suppress small cells and, when the total is published, hide what could be derived."""
    threshold = min_cell if isinstance(min_cell, MinCell) else MinCell(min_cell)
    primary = {label for label, n in counts.items() if n < threshold.value}
    total = sum(counts.values())
    complementary: set[str] = set()
    total_hidden = False
    if total_published:
        total_hidden = total < threshold.value
        if len(primary) == 1 and not total_hidden:
            # One small cell and a total of at least the minimum implies another cell exists.
            complementary.add(_smallest_visible(counts, primary))
    cells = tuple(
        _cell(
            label,
            n,
            "small" if label in primary else "complementary" if label in complementary else None,
        )
        for label, n in sorted(counts.items())
    )
    shown_total = total if total_published and not total_hidden else None
    return SuppressionResult(
        cells=cells,
        total=shown_total,
        total_suppressed=total_published and total_hidden,
        min_cell=threshold.value,
        min_cell_override=threshold.override_used,
    )


def _cell(label: str, n: int, reason: SuppressionReason | None) -> SuppressedCell:
    if reason is None:
        return SuppressedCell(label=label, n=n, suppressed=False)
    return SuppressedCell(label=label, n=None, suppressed=True, reason=reason)


def suppress_stat[T](
    value: T | None, *, n: int, min_cell: int | MinCell = DEFAULT_MIN_CELL
) -> T | Literal["suppressed"] | None:
    """Show a median or percentile only when its sample size meets the minimum."""
    threshold = min_cell.value if isinstance(min_cell, MinCell) else min_cell
    if value is None:
        return None
    return value if n >= threshold else SUPPRESSED
