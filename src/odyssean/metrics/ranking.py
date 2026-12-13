"""Ranking metrics over graded postings (FR-33): nDCG@k, P@k, Recall@k and average precision.

An item is `(rank, grade)`: `rank` is its 1-based position in the system's ranking, or `None` when
the system did not return it; `grade` is the label, 0 to 3. A grade of at least `RELEVANT_GRADE`
counts as relevant for the binary metrics. nDCG uses the gain 2^grade - 1. Every function is pure
and returns `None` when the metric is undefined (no relevant item), never a silent zero.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

RELEVANT_GRADE: Final = 2
Judged = tuple[int | None, int]


def _gain(grade: int) -> float:
    return float(2**grade - 1)


def _returned(items: Sequence[Judged]) -> list[Judged]:
    return sorted((i for i in items if i[0] is not None), key=lambda i: i[0] or 0)


def ndcg_at_k(items: Sequence[Judged], k: int) -> float | None:
    """Discounted gain of the top `k` returned, over the best possible top `k` of all items."""
    ideal = sorted((_gain(g) for _, g in items), reverse=True)[:k]
    best = sum(g / math.log2(pos + 2) for pos, g in enumerate(ideal))
    if best == 0:
        return None
    top = _returned(items)[:k]
    got = sum(_gain(g) / math.log2(pos + 2) for pos, (_, g) in enumerate(top))
    return got / best


def precision_at_k(items: Sequence[Judged], k: int) -> float:
    top = _returned(items)[:k]
    return sum(1 for _, g in top if g >= RELEVANT_GRADE) / k


def recall_at_k(items: Sequence[Judged], k: int) -> float | None:
    relevant = sum(1 for _, g in items if g >= RELEVANT_GRADE)
    if relevant == 0:
        return None
    found = sum(1 for _, g in _returned(items)[:k] if g >= RELEVANT_GRADE)
    return found / relevant


def average_precision(items: Sequence[Judged]) -> float | None:
    """Mean of precision at each relevant hit, over all relevant items (misses count 0)."""
    relevant = sum(1 for _, g in items if g >= RELEVANT_GRADE)
    if relevant == 0:
        return None
    hits = 0
    total = 0.0
    for position, (_, grade) in enumerate(_returned(items), start=1):
        if grade >= RELEVANT_GRADE:
            hits += 1
            total += hits / position
    return total / relevant
