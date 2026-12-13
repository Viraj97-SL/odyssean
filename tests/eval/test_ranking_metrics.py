"""FR-33: nDCG@k, P@k, Recall@k and MAP on hand-computed rankings."""

import math

import pytest

from odyssean.metrics.ranking import (
    Judged,
    average_precision,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)

# Ranked 1..4 with grades 3, 0, 2, 1; one relevant item (grade 2) is never returned.
ITEMS: list[Judged] = [(1, 3), (2, 0), (3, 2), (4, 1), (None, 2), (None, 0)]


def test_ndcg_matches_hand_computation() -> None:
    got = (7 / 1) + (0 / math.log2(3)) + (3 / math.log2(4))
    best = 7 + 3 / math.log2(3) + 3 / 2
    assert ndcg_at_k(ITEMS, 3) == pytest.approx(got / best)


def test_precision_and_recall_count_relevant_in_the_top_k() -> None:
    assert precision_at_k(ITEMS, 3) == pytest.approx(2 / 3)
    assert recall_at_k(ITEMS, 3) == pytest.approx(2 / 3)
    assert recall_at_k(ITEMS, 50) == pytest.approx(2 / 3)


def test_average_precision_counts_unreturned_relevant_as_misses() -> None:
    assert average_precision(ITEMS) == pytest.approx((1 / 1 + 2 / 3) / 3)


def test_metrics_are_undefined_without_relevant_items() -> None:
    nothing: list[Judged] = [(1, 0), (None, 1)]
    assert ndcg_at_k([(1, 0)], 10) is None
    assert recall_at_k(nothing, 10) is None
    assert average_precision(nothing) is None


def test_a_perfect_ranking_scores_one() -> None:
    perfect: list[Judged] = [(1, 3), (2, 3), (3, 2), (4, 0)]
    assert ndcg_at_k(perfect, 10) == pytest.approx(1.0)
