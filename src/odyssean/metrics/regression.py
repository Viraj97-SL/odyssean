"""Committed-baseline gate shared by the eval harnesses (FR-34, AC-34).

A baseline is `{tolerance, templates: {template: {metric: value}}}`. A metric regresses when it is
worse than its baseline by more than the tolerance: lower for a "higher is better" metric, higher
for a rate in `LOWER_IS_BETTER`. Metrics or templates absent from the baseline are not gated.
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict

LOWER_IS_BETTER: Final = frozenset({"hallucination_rate", "omission_rate", "trap_fp_rate"})
DEFAULT_TOLERANCE: Final = 0.02
ROUND: Final = 4


class Baseline(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tolerance: float = DEFAULT_TOLERANCE
    templates: dict[str, dict[str, float]]


class TemplateScores(BaseModel):
    """Counts and rates for one template (or document style)."""

    model_config = ConfigDict(frozen=True)

    n: int
    metrics: dict[str, float]


class Regression(BaseModel):
    model_config = ConfigDict(frozen=True)

    template: str
    metric: str
    baseline: float
    current: float


def find_regressions(templates: dict[str, TemplateScores], baseline: Baseline) -> list[Regression]:
    found: list[Regression] = []
    for name, wanted in sorted(baseline.templates.items()):
        scores = templates.get(name)
        for metric, base in sorted(wanted.items()):
            current = scores.metrics.get(metric) if scores else None
            if current is None:
                found.append(Regression(template=name, metric=metric, baseline=base, current=-1.0))
                continue
            worse = (
                current > base + baseline.tolerance
                if metric in LOWER_IS_BETTER
                else current < base - baseline.tolerance
            )
            if worse:
                found.append(
                    Regression(template=name, metric=metric, baseline=base, current=current)
                )
    return found


def baseline_from(templates: dict[str, TemplateScores], metrics: tuple[str, ...]) -> Baseline:
    """A baseline holding the current value of each of `metrics` per template."""
    return Baseline(
        templates={
            name: {m: round(s.metrics[m], ROUND) for m in metrics if m in s.metrics}
            for name, s in sorted(templates.items())
        }
    )


def render_regressions(failures: list[Regression]) -> str:
    if not failures:
        return "Gate: PASS (no metric below the committed baseline minus the tolerance)"
    lines = ["Gate: FAIL"]
    lines += [
        f"- {f.template} {f.metric}: {f.current:.3f} vs baseline {f.baseline:.3f}" for f in failures
    ]
    return "\n".join(lines)
