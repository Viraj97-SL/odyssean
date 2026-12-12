"""Statistics for the snapshot (R-04, FR-37, FR-44), standard library only.

- Wilson score interval for shares (stable at small n and at 0 or 1).
- Percentiles by linear interpolation, and a seeded bootstrap interval for the median.
- A fixed-source-weight index: source shares held at a base period, so a change in the source
  mix alone cannot move the series (R-04 section D).
- A Mann-Kendall trend test (normal approximation with tie correction), reported only when at
  least `MK_MIN_WEEKS` weeks have data.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

Z_95: Final = 1.959963984540054
BOOTSTRAP_RESAMPLES: Final = 1_000
MK_MIN_WEEKS: Final = 6  # R-04: trend alerts need at least six weeks
MK_ALPHA: Final = 0.05

Direction = Literal["rising", "falling", "flat"]


def wilson_interval(successes: int, n: int, *, z: float = Z_95) -> tuple[float, float] | None:
    """95% Wilson score interval for a share, or None when there is no sample."""
    if n <= 0:
        return None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    low = 0.0 if successes == 0 else max(0.0, centre - half)  # exact at the edges
    high = 1.0 if successes == n else min(1.0, centre + half)
    return low, high


def percentile(values: Sequence[float], pct: float) -> float:
    """Linear-interpolation percentile (pct in 0..100) of a non-empty sample."""
    ordered = sorted(values)
    rank = (len(ordered) - 1) * pct / 100
    lower = math.floor(rank)
    upper = math.ceil(rank)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (rank - lower)


def bootstrap_median_interval(
    values: Sequence[float], *, seed: int, resamples: int = BOOTSTRAP_RESAMPLES
) -> tuple[float, float] | None:
    """Seeded 95% percentile-bootstrap interval for the median; None for an empty sample."""
    if not values:
        return None
    rng = random.Random(seed)  # noqa: S311 - reproducible resampling, not security
    sample = list(values)
    medians = sorted(percentile(rng.choices(sample, k=len(sample)), 50) for _ in range(resamples))
    return percentile(medians, 2.5), percentile(medians, 97.5)


def fixed_weight_index(
    values: Mapping[str, Sequence[float | None]], *, base_counts: Mapping[str, int]
) -> list[float | None]:
    """Weighted mean of per-source series with weights fixed at the base-period source shares.

    A source with no value in a week (an outage, or too small to publish) drops out and the
    remaining weights are renormalised, so the index stays comparable. A week where no source
    has a value is None.
    """
    weeks = max((len(series) for series in values.values()), default=0)
    out: list[float | None] = []
    for week in range(weeks):
        pairs = [
            (base_counts.get(source, 0), series[week])
            for source, series in values.items()
            if week < len(series) and series[week] is not None
        ]
        weight = sum(w for w, _ in pairs)
        out.append(sum(w * v for w, v in pairs if v is not None) / weight if weight > 0 else None)
    return out


class TrendResult(BaseModel):
    """Mann-Kendall result: Kendall's tau, two-sided p-value and the direction."""

    model_config = ConfigDict(frozen=True)

    n: int
    tau: float
    p_value: float
    direction: Direction
    significant: bool


def _mk_statistic(series: Sequence[float]) -> int:
    return sum(
        (series[j] > series[i]) - (series[j] < series[i])
        for i in range(len(series))
        for j in range(i + 1, len(series))
    )


def _mk_variance(series: Sequence[float]) -> float:
    n = len(series)
    ties = sum(t * (t - 1) * (2 * t + 5) for t in Counter(series).values() if t > 1)
    return (n * (n - 1) * (2 * n + 5) - ties) / 18


def mann_kendall(
    series: Sequence[float | None], *, min_weeks: int = MK_MIN_WEEKS
) -> TrendResult | None:
    """Trend test over the weeks that have data; None when fewer than `min_weeks` do."""
    present = [v for v in series if v is not None]
    n = len(present)
    if n < min_weeks:
        return None
    s = _mk_statistic(present)
    variance = _mk_variance(present)
    z = 0.0 if variance <= 0 or s == 0 else (s - math.copysign(1, s)) / math.sqrt(variance)
    p_value = math.erfc(abs(z) / math.sqrt(2))
    direction: Direction = "flat" if s == 0 else "rising" if s > 0 else "falling"
    return TrendResult(
        n=n,
        tau=s / (n * (n - 1) / 2),
        p_value=p_value,
        direction=direction,
        significant=p_value < MK_ALPHA and s != 0,
    )
