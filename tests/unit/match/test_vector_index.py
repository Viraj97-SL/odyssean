"""FR-16, assumption 10, C50: exact in-process cosine search, deterministic, ties by job_id."""

from __future__ import annotations

import math

import numpy as np
import pytest

from odyssean.match.vector_index import ExactCosineIndex, VectorIndex


def _cosine(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return 0.0 if na == 0 or nb == 0 else sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def _vectors(n: int, dim: int, seed: int) -> dict[str, list[float]]:
    rng = np.random.default_rng(seed)
    return {f"j{i:03d}": [float(x) for x in rng.uniform(-1, 1, dim)] for i in range(n)}


def _fill(index: ExactCosineIndex, vectors: dict[str, list[float]]) -> None:
    index.upsert([(job_id, f"h-{job_id}", vec) for job_id, vec in vectors.items()])


def test_topn_matches_bruteforce_reference() -> None:
    """The numpy result equals a pure-Python brute-force ranking."""
    vectors = _vectors(60, 8, seed=1)
    query = _vectors(1, 8, seed=2)["j000"]
    index = ExactCosineIndex(8)
    _fill(index, vectors)
    expected = sorted(
        ((job_id, _cosine(query, vec)) for job_id, vec in vectors.items()),
        key=lambda item: (-round(item[1], 9), item[0]),
    )[:10]
    hits = index.search(query, 10)
    assert [h.job_id for h in hits] == [job_id for job_id, _ in expected]
    assert [h.rank for h in hits] == list(range(1, 11))
    for hit, (_, score) in zip(hits, expected, strict=True):
        assert hit.score == pytest.approx(score, abs=1e-6)


def test_ties_break_by_job_id_whatever_the_insert_order() -> None:
    same = [1.0, 0.0]
    forward, backward = ExactCosineIndex(2), ExactCosineIndex(2)
    forward.upsert([(i, "h", same) for i in ("b", "a", "c")])
    backward.upsert([(i, "h", same) for i in ("c", "a", "b")])
    assert [h.job_id for h in forward.search([1.0, 0.0], 3)] == ["a", "b", "c"]
    assert forward.search([1.0, 0.0], 3) == backward.search([1.0, 0.0], 3)


def test_scaling_a_vector_does_not_change_its_score() -> None:
    index = ExactCosineIndex(2)
    index.upsert([("a", "h1", [3.0, 4.0]), ("b", "h2", [0.6, 0.8])])
    hits = index.search([1.0, 0.0], 2)
    assert hits[0].score == pytest.approx(hits[1].score)


def test_upsert_skips_unchanged_hash_and_replaces_changed() -> None:
    index = ExactCosineIndex(2)
    assert index.upsert([("a", "h1", [1.0, 0.0])]) == 1
    assert index.upsert([("a", "h1", [0.0, 1.0])]) == 0  # same hash: kept as is
    assert index.search([1.0, 0.0], 1)[0].score == pytest.approx(1.0)
    assert index.upsert([("a", "h2", [0.0, 1.0])]) == 1
    assert index.search([1.0, 0.0], 1)[0].score == pytest.approx(0.0)
    assert len(index) == 1


def test_remove_drops_entries_and_ignores_unknown_ids() -> None:
    index = ExactCosineIndex(2)
    index.upsert([("a", "h", [1.0, 0.0]), ("b", "h", [0.0, 1.0])])
    index.remove(["a", "zzz"])
    assert [h.job_id for h in index.search([1.0, 1.0], 5)] == ["b"]


def test_zero_vector_scores_zero_and_empty_index_returns_nothing() -> None:
    index = ExactCosineIndex(2)
    assert index.search([1.0, 0.0], 5) == []
    index.upsert([("z", "h", [0.0, 0.0]), ("a", "h", [1.0, 0.0])])
    hits = index.search([1.0, 0.0], 5)
    assert [(h.job_id, h.score) for h in hits] == [("a", pytest.approx(1.0)), ("z", 0.0)]
    assert index.search([0.0, 0.0], 5)[0].score == 0.0
    assert index.search([1.0, 0.0], 0) == []


def test_wrong_dimension_is_refused() -> None:
    index = ExactCosineIndex(3)
    with pytest.raises(ValueError, match="dimension"):
        index.upsert([("a", "h", [1.0, 0.0])])
    with pytest.raises(ValueError, match="dimension"):
        index.search([1.0], 1)
    with pytest.raises(ValueError, match="positive"):
        ExactCosineIndex(0)


def test_exact_index_satisfies_the_protocol() -> None:
    index: VectorIndex = ExactCosineIndex(2)
    assert len(index) == 0
