"""pass@k and pass^k from n trials with c successes (FR-12).

pass@k  = 1 - C(n-c, k) / C(n, k)   unbiased chance that at least one of k draws succeeds
pass^k  = C(c, k) / C(n, k)         unbiased chance that all k draws succeed
`math.comb` is exact for integers, so there is no overflow or cancellation to manage.
"""

from __future__ import annotations

from collections.abc import Sequence
from math import comb
from typing import Final

from pydantic import BaseModel, ConfigDict

REPORTED_KS: Final = (1, 3)


def _check(n: int, c: int, k: int) -> None:
    if n < 1:
        raise ValueError("n must be at least 1")
    if not 0 <= c <= n:
        raise ValueError("c must satisfy 0 <= c <= n")
    if not 1 <= k <= n:
        raise ValueError("k must satisfy 1 <= k <= n")


def pass_at_k(n: int, c: int, k: int) -> float:
    _check(n, c, k)
    return 1.0 - comb(n - c, k) / comb(n, k)


def pass_pow_k(n: int, c: int, k: int) -> float:
    _check(n, c, k)
    return comb(c, k) / comb(n, k)


class KScore(BaseModel):
    model_config = ConfigDict(frozen=True)

    k: int
    pass_at_k: float
    pass_pow_k: float


class ScoreReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    n: int
    successes: int
    scores: tuple[KScore, ...]


def score_trials(outcomes: Sequence[bool]) -> ScoreReport:
    """Score one scenario over its trials for k = 1, 3 and n (k above n is skipped)."""
    n = len(outcomes)
    if n == 0:
        raise ValueError("at least one trial is required")
    c = sum(outcomes)
    ks = sorted({k for k in (*REPORTED_KS, n) if k <= n})
    scores = tuple(
        KScore(k=k, pass_at_k=pass_at_k(n, c, k), pass_pow_k=pass_pow_k(n, c, k)) for k in ks
    )
    return ScoreReport(n=n, successes=c, scores=scores)
