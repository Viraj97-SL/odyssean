"""The committed baseline for `metrics apply-map` and the regression check (FR-29, AC-29).

The gate fails when deterministic accuracy falls below the baseline minus the tolerance, and when
the wrong-fill rate rises above the baseline plus the tolerance (a wrong fill is the costly error).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.metrics.apply_map import ApplyMapReport, AtsMetrics

DEFAULT_TOLERANCE: Final = 0.02
OVERALL: Final = "overall"
ARM: Final = "deterministic"


class ApplyMapBaseline(BaseModel):
    model_config = ConfigDict(frozen=True)

    tolerance: float = Field(default=DEFAULT_TOLERANCE, ge=0.0, le=1.0)
    accuracy: dict[str, float]
    wrong_fill_rate: dict[str, float]


def _rows(report: ApplyMapReport) -> dict[str, AtsMetrics]:
    arm = report.arms[ARM]
    if arm.overall is None:
        return {}
    return {OVERALL: arm.overall, **arm.per_ats}


def baseline_from(report: ApplyMapReport, tolerance: float = DEFAULT_TOLERANCE) -> ApplyMapBaseline:
    rows = _rows(report)
    return ApplyMapBaseline(
        tolerance=tolerance,
        accuracy={k: m.accuracy.value or 0.0 for k, m in rows.items()},
        wrong_fill_rate={k: m.wrong_fill_rate.value or 0.0 for k, m in rows.items()},
    )


def load_baseline(path: Path) -> ApplyMapBaseline:
    return ApplyMapBaseline.model_validate(json.loads(path.read_text(encoding="utf-8")))


def regressions(report: ApplyMapReport, baseline: ApplyMapBaseline) -> list[str]:
    """Human-readable regressions; empty when the report holds the baseline."""
    rows = _rows(report)
    found: list[str] = []
    for name, floor in baseline.accuracy.items():
        row = rows.get(name)
        value = None if row is None else row.accuracy.value
        if value is None or value < floor - baseline.tolerance:
            found.append(
                f"{name}: accuracy {value} is below baseline {floor} - {baseline.tolerance}"
            )
    for name, ceiling in baseline.wrong_fill_rate.items():
        row = rows.get(name)
        value = None if row is None else row.wrong_fill_rate.value
        if value is None or value > ceiling + baseline.tolerance:
            found.append(
                f"{name}: wrong-fill rate {value} is above baseline "
                f"{ceiling} + {baseline.tolerance}"
            )
    return found
