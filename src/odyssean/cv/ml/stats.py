"""Bootstrap confidence intervals over CVs (EXP-018). Fixed seed, stdlib only."""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from typing import Final

DEFAULT_RESAMPLES: Final = 1000
BOOTSTRAP_SEED: Final = 20260713
LOW_Q: Final = 0.025
HIGH_Q: Final = 0.975


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    position = q * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def bootstrap_ci[T](
    items: Sequence[T],
    statistic: Callable[[Sequence[T]], float],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float, float]:
    """95 percent percentile interval of `statistic` over CVs resampled with replacement."""
    if not items:
        return (0.0, 0.0)
    rng = random.Random(seed)  # noqa: S311 - a seeded resampler, not a security control
    draws = [statistic([items[rng.randrange(len(items))] for _ in items]) for _ in range(resamples)]
    return (percentile(draws, LOW_Q), percentile(draws, HIGH_Q))


def paired_bootstrap_ci[T](
    left: Sequence[T],
    right: Sequence[T],
    statistic: Callable[[Sequence[T]], float],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float, float]:
    """95 percent interval of `statistic(left) - statistic(right)` where item i of each side is
    the same CV, resampled together."""
    if len(left) != len(right):
        raise ValueError("paired samples must be the same length")
    if not left:
        return (0.0, 0.0)
    rng = random.Random(seed)  # noqa: S311
    diffs: list[float] = []
    for _ in range(resamples):
        picks = [rng.randrange(len(left)) for _ in left]
        diffs.append(statistic([left[i] for i in picks]) - statistic([right[i] for i in picks]))
    return (percentile(diffs, LOW_Q), percentile(diffs, HIGH_Q))
