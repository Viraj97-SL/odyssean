"""Pure metric functions for the baseline harness (FR-34, T74).

Everything here is deterministic: no clock, no randomness except the seeded bootstrap. Inputs are
plain values and results are plain numbers (or small immutable models), so the harness can be
tested without a database. Ratios with an empty denominator return None, never 0, so a report
cannot show "0% coverage" for a metric that had nothing to measure.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable, Hashable, Mapping, Sequence
from itertools import combinations
from typing import Final

from pydantic import BaseModel, ConfigDict

BOOTSTRAP_RESAMPLES: Final = 200
CI_LEVEL: Final = 0.95
ROUND_DIGITS: Final = 6


class PRF(BaseModel):
    """Precision, recall and F1; each is None when its denominator is zero."""

    model_config = ConfigDict(frozen=True)

    precision: float | None
    recall: float | None
    f1: float | None


class SalaryError(BaseModel):
    """Annual-midpoint error in GBP over the items that have a true salary and a prediction."""

    model_config = ConfigDict(frozen=True)

    mae: float | None
    scored: int
    missed: int  # truth has a salary, the system found none
    spurious: int  # truth has no salary, the system invented one


def rounded(value: float | None) -> float | None:
    return None if value is None else round(value, ROUND_DIGITS)


def ratio(numerator: float, denominator: float) -> float | None:
    return None if denominator == 0 else numerator / denominator


def coverage(expected: set[str], found: set[str]) -> float | None:
    """Share of the labelled sample that the system also holds (stage 1)."""
    return ratio(len(expected & found), len(expected))


def fetch_success(ok: int, attempted: int) -> float | None:
    """Share of attempted source fetches that completed (stage 2)."""
    return ratio(ok, attempted)


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile, `q` in (0, 100]; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def freshness_lag_hours(lags_hours: Sequence[float]) -> float | None:
    """Median hours between a posting going live and the system holding it (stage 2)."""
    return percentile(lags_hours, 50)


def cost_per_1k(cost_usd: float, jobs: int) -> float | None:
    return None if jobs == 0 else cost_usd / jobs * 1000


def schema_valid_rate(valid: int, total: int) -> float | None:
    return ratio(valid, total)


def field_completeness(
    rows: Sequence[Mapping[str, object]], fields: Sequence[str]
) -> dict[str, float | None]:
    """Per field, the share of rows where it is present (not None, not blank text)."""

    def present(value: object) -> bool:
        return value is not None and not (isinstance(value, str) and not value.strip())

    return {f: ratio(sum(present(r.get(f)) for r in rows), len(rows)) for f in fields}


def prf(true_positive: int, false_positive: int, false_negative: int) -> PRF:
    precision = ratio(true_positive, true_positive + false_positive)
    recall = ratio(true_positive, true_positive + false_negative)
    f1 = None
    if precision is not None and recall is not None:
        f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    return PRF(precision=precision, recall=recall, f1=f1)


def cluster_pairs(cluster_of: Mapping[str, str]) -> set[frozenset[str]]:
    """Every unordered pair of items that share a cluster id."""
    members: dict[str, list[str]] = {}
    for item, cluster in cluster_of.items():
        members.setdefault(cluster, []).append(item)
    return {frozenset(p) for group in members.values() for p in combinations(sorted(group), 2)}


def pair_prf(predicted: set[frozenset[str]], truth: set[frozenset[str]]) -> PRF:
    """Pairwise precision, recall and F1 of predicted duplicate pairs (stage 4)."""
    hit = len(predicted & truth)
    return prf(hit, len(predicted - truth), len(truth - predicted))


def bcubed(predicted: Mapping[str, str], truth: Mapping[str, str]) -> PRF:
    """B-cubed precision, recall and F1 over the items present in both clusterings."""
    items = sorted(predicted.keys() & truth.keys())
    if not items:
        return PRF(precision=None, recall=None, f1=None)
    pred_size = Counter(predicted[i] for i in items)
    true_size = Counter(truth[i] for i in items)
    both = Counter((predicted[i], truth[i]) for i in items)
    precision = sum(both[(predicted[i], truth[i])] / pred_size[predicted[i]] for i in items)
    recall = sum(both[(predicted[i], truth[i])] / true_size[truth[i]] for i in items)
    p, r = precision / len(items), recall / len(items)
    return PRF(precision=p, recall=r, f1=0.0 if p + r == 0 else 2 * p * r / (p + r))


def unique_count_error(predicted: Mapping[str, str], truth: Mapping[str, str]) -> float | None:
    """Signed relative error of the number of distinct jobs (negative: over-merged)."""
    items = predicted.keys() & truth.keys()
    true_unique = len({truth[i] for i in items})
    return ratio(len({predicted[i] for i in items}) - true_unique, true_unique)


def accuracy(truth: Sequence[Hashable], predicted: Sequence[Hashable]) -> float | None:
    return ratio(sum(t == p for t, p in zip(truth, predicted, strict=True)), len(truth))


def macro_f1(truth: Sequence[Hashable], predicted: Sequence[Hashable]) -> float | None:
    """Unweighted mean of per-label F1 over the labels that occur in the truth."""
    if len(truth) != len(predicted):
        raise ValueError("truth and predicted must have the same length")
    scores: list[float] = []
    for label in sorted({str(t) for t in truth}):
        tp = sum(str(t) == label and str(p) == label for t, p in zip(truth, predicted, strict=True))
        fp = sum(str(t) != label and str(p) == label for t, p in zip(truth, predicted, strict=True))
        fn = sum(str(t) == label and str(p) != label for t, p in zip(truth, predicted, strict=True))
        scores.append(prf(tp, fp, fn).f1 or 0.0)
    return sum(scores) / len(scores) if scores else None


def set_micro_f1(truth: Sequence[set[str]], predicted: Sequence[set[str]]) -> PRF:
    """Micro-averaged precision, recall and F1 of per-item label sets (skills)."""
    if len(truth) != len(predicted):
        raise ValueError("truth and predicted must have the same length")
    hit = sum(len(t & p) for t, p in zip(truth, predicted, strict=True))
    extra = sum(len(p - t) for t, p in zip(truth, predicted, strict=True))
    missed = sum(len(t - p) for t, p in zip(truth, predicted, strict=True))
    return prf(hit, extra, missed)


def salary_midpoint_error(
    truth: Sequence[tuple[float, float] | None], predicted: Sequence[tuple[float, float] | None]
) -> SalaryError:
    """Mean absolute error of the annual midpoint, with misses and inventions counted apart."""
    if len(truth) != len(predicted):
        raise ValueError("truth and predicted must have the same length")
    errors: list[float] = []
    missed = spurious = 0
    for t, p in zip(truth, predicted, strict=True):
        if t is not None and p is not None:
            errors.append(abs((t[0] + t[1]) / 2 - (p[0] + p[1]) / 2))
        elif t is not None:
            missed += 1
        elif p is not None:
            spurious += 1
    mae = sum(errors) / len(errors) if errors else None
    return SalaryError(mae=mae, scored=len(errors), missed=missed, spurious=spurious)


def bootstrap_ci(
    size: int,
    statistic: Callable[[list[int]], float | None],
    seed: int,
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
) -> tuple[float, float] | None:
    """Percentile bootstrap interval of `statistic` over resampled item indices (seeded)."""
    if size == 0:
        return None
    rng = random.Random(seed)  # noqa: S311 - a seeded resampler, not security
    draws = sorted(
        value
        for _ in range(resamples)
        if (value := statistic([rng.randrange(size) for _ in range(size)])) is not None
    )
    if not draws:
        return None
    tail = (1 - CI_LEVEL) / 2
    low = draws[int(tail * (len(draws) - 1))]
    high = draws[math.ceil((1 - tail) * (len(draws) - 1))]
    return low, high
