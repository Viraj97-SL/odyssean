"""Judge calibration metrics against human grades (FR-19, EXP-021): kappa, PABAK, weighted kappa.

Grades are 0 to 3. Cohen's kappa and PABAK use the collapsed grades (relevant is 2 or 3, as
pre-registered in EXP-021); linear and quadratic weighted kappa, the confusion matrix and the mean
bias use the four grades. Every agreement statistic and the bias come with a percentile bootstrap
95% interval over graded pairs. Conventions follow `metrics.agreement`: when both raters use one
single class, kappa is undefined and returned as 1.0 because agreement is total.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from odyssean.evals.retrieval_stats import DEFAULT_RESAMPLES, DEFAULT_SEED, Estimate
from odyssean.metrics.agreement import cohens_kappa, pabak
from odyssean.metrics.functions import bootstrap_ci

GRADES: Final = (0, 1, 2, 3)
RELEVANT_FROM: Final = 2
MAX_GRADE: Final = 3
Weighting = Literal["linear", "quadratic"]


def score_to_grade(score: float) -> int:
    """The judge's 0..1 score as a grade 0..3: `round(3 * score)` (half rounds up)."""
    return min(MAX_GRADE, max(0, int(MAX_GRADE * score + 0.5)))


def collapse(grade: int) -> int:
    """1 when the grade is relevant (2 or 3), else 0."""
    return int(grade >= RELEVANT_FROM)


def confusion_matrix(human: Sequence[int], judge: Sequence[int]) -> list[list[int]]:
    """Counts with the human grade in rows and the judge grade in columns."""
    _paired(human, judge)
    matrix = [[0] * len(GRADES) for _ in GRADES]
    for h, j in zip(human, judge, strict=True):
        matrix[h][j] += 1
    return matrix


def weighted_kappa(human: Sequence[int], judge: Sequence[int], weighting: Weighting) -> float:
    """1 - observed weighted disagreement / expected weighted disagreement (1.0 if no spread)."""
    matrix = confusion_matrix(human, judge)
    n = len(human)
    rows = [sum(r) for r in matrix]
    cols = [sum(matrix[i][j] for i in range(len(GRADES))) for j in range(len(GRADES))]
    power = 1 if weighting == "linear" else 2
    observed = expected = 0.0
    for i in range(len(GRADES)):
        for j in range(len(GRADES)):
            weight = (abs(i - j) / MAX_GRADE) ** power
            observed += weight * matrix[i][j]
            expected += weight * rows[i] * cols[j] / n
    return 1.0 if expected == 0.0 else 1.0 - observed / expected


def mean_bias(human: Sequence[int], judge: Sequence[int]) -> float:
    """Mean of judge grade minus human grade; positive means the judge is more generous."""
    _paired(human, judge)
    return sum(j - h for h, j in zip(human, judge, strict=True)) / len(human)


def _paired(human: Sequence[int], judge: Sequence[int]) -> None:
    if len(human) != len(judge):
        raise ValueError("human and judge grades must be for the same pairs")
    if not human:
        raise ValueError("calibration needs at least one graded pair")
    if any(g not in GRADES for g in (*human, *judge)):
        raise ValueError("grades must be integers 0 to 3")


@dataclass(frozen=True)
class Calibration:
    """Agreement of one judge with the human grades over `n` graded pairs."""

    n: int
    kappa: Estimate
    pabak: Estimate
    kappa_linear: Estimate
    kappa_quadratic: Estimate
    bias: Estimate
    confusion: list[list[int]]


def _interval(
    n: int, stat: Callable[[list[int]], float], point: float, seed: int, resamples: int
) -> Estimate:
    interval = bootstrap_ci(n, stat, seed, resamples=resamples)
    low, high = interval if interval else (point, point)
    return Estimate(point, min(low, point), max(high, point), n)


def calibrate(
    human: Sequence[int],
    judge: Sequence[int],
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> Calibration:
    """All EXP-021 agreement statistics with bootstrap intervals (the same resamples for each)."""
    _paired(human, judge)
    n = len(human)
    h_bin, j_bin = [collapse(g) for g in human], [collapse(g) for g in judge]

    def pick(values: Sequence[int], idx: list[int]) -> list[int]:
        return [values[i] for i in idx]

    def kappa(idx: list[int]) -> float:
        return cohens_kappa(pick(h_bin, idx), pick(j_bin, idx))

    def pabak_of(idx: list[int]) -> float:
        return pabak(pick(h_bin, idx), pick(j_bin, idx), categories=(0, 1))

    def weighted(weighting: Weighting) -> Callable[[list[int]], float]:
        return lambda idx: weighted_kappa(pick(human, idx), pick(judge, idx), weighting)

    def bias(idx: list[int]) -> float:
        return mean_bias(pick(human, idx), pick(judge, idx))

    every = list(range(n))
    return Calibration(
        n=n,
        kappa=_interval(n, kappa, kappa(every), seed, resamples),
        pabak=_interval(n, pabak_of, pabak_of(every), seed, resamples),
        kappa_linear=_interval(n, weighted("linear"), weighted("linear")(every), seed, resamples),
        kappa_quadratic=_interval(
            n, weighted("quadratic"), weighted("quadratic")(every), seed, resamples
        ),
        bias=_interval(n, bias, bias(every), seed, resamples),
        confusion=confusion_matrix(human, judge),
    )
