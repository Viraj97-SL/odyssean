"""Statistics for the retrieval experiment: per-query nDCG@10, bootstrap intervals, pairing.

All resampling goes through `metrics.functions.bootstrap_ci` with one seed, so every statistic
sees the same resampled query indices and differences are paired. nDCG comes from
`metrics.ranking`; this module adds only the glue (unjudged items are grade 0).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.evals.pair_set import PairQuery
from odyssean.metrics.functions import bootstrap_ci
from odyssean.metrics.ranking import ndcg_at_k

K: Final = 10
DEFAULT_RESAMPLES: Final = 10_000
DEFAULT_SEED: Final = 20261214
P50: Final = 50.0
P95: Final = 95.0


@dataclass(frozen=True)
class Estimate:
    value: float
    low: float
    high: float
    n: int


def query_ndcg(query: PairQuery, ranked_ids: Sequence[str]) -> float | None:
    """nDCG@10 of `ranked_ids`; candidates not returned are ranked `None` (grade still counts)."""
    position = {job_id: rank for rank, job_id in enumerate(ranked_ids, 1)}
    items = [(position.get(c.job_id), c.grade) for c in query.candidates]
    return ndcg_at_k(items, K)


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (q in 0..100) of a non-empty sample."""
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def _mean(values: Sequence[float], indices: list[int]) -> float:
    return sum(values[i] for i in indices) / len(indices)


def estimate(
    values: Sequence[float], *, seed: int = DEFAULT_SEED, resamples: int = DEFAULT_RESAMPLES
) -> Estimate:
    """Mean with a percentile bootstrap 95% interval over the items."""
    point = sum(values) / len(values)
    interval = bootstrap_ci(len(values), lambda idx: _mean(values, idx), seed, resamples=resamples)
    low, high = interval if interval else (point, point)
    return Estimate(point, min(low, point), max(high, point), len(values))


def paired_difference(
    arm: Sequence[float],
    base: Sequence[float],
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> Estimate:
    """Mean of `arm - base` per query with a bootstrap 95% interval on the same resamples."""
    if len(arm) != len(base):
        raise ValueError("paired samples must have the same length")
    return estimate([a - b for a, b in zip(arm, base, strict=True)], seed=seed, resamples=resamples)


def percentile_estimate(
    values: Sequence[float],
    q: float,
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> Estimate:
    """A percentile of the sample with a bootstrap 95% interval."""
    point = percentile(values, q)
    interval = bootstrap_ci(
        len(values),
        lambda idx: percentile([values[i] for i in idx], q),
        seed,
        resamples=resamples,
    )
    low, high = interval if interval else (point, point)
    return Estimate(point, min(low, point), max(high, point), len(values))
