"""Validation gate run before any snapshot output is written (FR-42, T66).

Checks: no NaN or infinity in the aggregates that feed the charts, no overlapping labels, no
empty chart cards, the weekly salary median within a threshold of the rolling median, and no
personal data in the rendered text (T-16). Every failing check is named; the caller writes
nothing when any fails.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from matplotlib.figure import Figure
from matplotlib.text import Text
from pydantic import BaseModel, ConfigDict

from atalanta.domain.errors import AtalantaError
from atalanta.pii.strip import strip_pii
from atalanta.snapshot.charts import Chart
from atalanta.snapshot.models import SnapshotData

EXIT_VALIDATION_FAILED: Final = 3  # SPEC-001 8.3: policy refusal / validation gate


class CheckFailure(BaseModel):
    model_config = ConfigDict(frozen=True)

    check: str
    detail: str


class ValidationFailedError(AtalantaError):
    """One or more checks failed; nothing may be published (exit code 3)."""

    exit_code = EXIT_VALIDATION_FAILED

    def __init__(self, failures: Sequence[CheckFailure]) -> None:
        self.failures = tuple(failures)
        super().__init__(
            "snapshot validation failed: " + "; ".join(f"{f.check}: {f.detail}" for f in failures)
        )


def _non_finite_paths(value: Any, path: str) -> Iterable[str]:
    if isinstance(value, float) and not math.isfinite(value):
        yield path
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _non_finite_paths(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list | tuple):
        for i, item in enumerate(value):
            yield from _non_finite_paths(item, f"{path}[{i}]")


def check_finite(data: SnapshotData) -> list[CheckFailure]:
    paths = list(_non_finite_paths(data.model_dump(mode="python"), ""))
    if not paths:
        return []
    return [CheckFailure(check="finite", detail="NaN or infinity at " + ", ".join(paths[:5]))]


def _undrawn_tick_labels(figure: Figure) -> set[int]:
    """Tick labels outside the axis limits: matplotlib keeps them but never draws them."""
    hidden: set[int] = set()
    for ax in figure.axes:
        for axis in (ax.xaxis, ax.yaxis):
            low, high = sorted(axis.get_view_interval())
            slack = (high - low) * 1e-9
            for tick in axis.get_major_ticks():
                if not low - slack <= tick.get_loc() <= high + slack:
                    hidden.update((id(tick.label1), id(tick.label2)))
    return hidden


def _overlapping_pairs(figure: Figure) -> list[tuple[str, str]]:
    figure.canvas.draw()
    renderer = figure.canvas.get_renderer()  # type: ignore[attr-defined]
    hidden = _undrawn_tick_labels(figure)
    boxes = [
        (t.get_text().strip(), t.get_window_extent(renderer))
        for t in figure.findobj(Text)
        if t.get_visible() and t.get_text().strip() and id(t) not in hidden
    ]
    pairs: list[tuple[str, str]] = []
    for i, (a, box_a) in enumerate(boxes):
        for b, box_b in boxes[i + 1 :]:
            if box_a.overlaps(box_b):
                pairs.append((a, b))
    return pairs


def _is_empty(ax: Any) -> bool:
    drawn = ax.lines or ax.patches or ax.collections or ax.images or ax.texts or ax.containers
    return not drawn


def check_charts(charts: Sequence[Chart]) -> list[CheckFailure]:
    failures: list[CheckFailure] = []
    for chart in charts:
        if any(_is_empty(ax) for ax in chart.figure.axes):
            failures.append(CheckFailure(check="empty_card", detail=chart.filename))
        pairs = _overlapping_pairs(chart.figure)
        if pairs:
            shown = ", ".join(f"'{a}' / '{b}'" for a, b in pairs[:3])
            failures.append(
                CheckFailure(check="label_collision", detail=f"{chart.filename}: {shown}")
            )
    return failures


def check_salary_consistency(data: SnapshotData, threshold: float) -> list[CheckFailure]:
    """Flag a weekly median that sits further from the rolling median than `threshold`."""
    weekly = data.salary[0] if data.salary else None
    rolling = data.salary_rolling
    if weekly is None or rolling is None or weekly.median is None or not rolling.median:
        return []
    gap = abs(weekly.median - rolling.median) / rolling.median
    if gap <= threshold:
        return []
    detail = (
        f"weekly median £{weekly.median:,.0f} is {gap:.0%} from the rolling median "
        f"£{rolling.median:,.0f} (threshold {threshold:.0%})"
    )
    return [CheckFailure(check="salary_divergence", detail=detail)]


def check_pii(texts: Mapping[str, str]) -> list[CheckFailure]:
    """The rendered text carries no email, phone number, profile URL or handle."""
    failures: list[CheckFailure] = []
    for name, text in sorted(texts.items()):
        counts = strip_pii(text).counts
        if counts:
            kinds = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
            failures.append(CheckFailure(check="pii", detail=f"{name}: {kinds}"))
    return failures


def validate_snapshot(
    data: SnapshotData,
    charts: Sequence[Chart],
    texts: Mapping[str, str],
    divergence_threshold: float,
) -> list[CheckFailure]:
    return [
        *check_finite(data),
        *check_charts(charts),
        *check_salary_consistency(data, divergence_threshold),
        *check_pii(texts),
    ]


def require_valid(
    data: SnapshotData,
    charts: Sequence[Chart],
    texts: Mapping[str, str],
    divergence_threshold: float,
) -> None:
    """Raise `ValidationFailedError` naming every failed check."""
    failures = validate_snapshot(data, charts, texts, divergence_threshold)
    if failures:
        raise ValidationFailedError(failures)
