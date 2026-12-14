"""SPEC-005 FR-1 (AC-1): the seeded, stratified sampler core and the read-only local reader."""

from collections import Counter

from odyssean.evals.sampling.sample import Candidate, corpus_id, draw_postings

FAMILIES = ("ml_engineer", "data_scientist", "analyst", "other")
SENIORITIES = ("junior", "mid", "senior", "unknown")


def _pool() -> list[Candidate]:
    """Synthetic candidates: a big source, a small one, and one rare role family."""
    rows: list[Candidate] = []
    for index in range(300):
        family = "ml_engineer" if index % 3 else "data_scientist"
        rows.append(Candidate(f"big-{index:03d}", "src_big", family, SENIORITIES[index % 4], "h"))
    for index in range(60):
        rows.append(Candidate(f"small-{index:03d}", "src_small", "analyst", "mid", "h"))
    rows += [Candidate(f"rare-{i}", "src_big", "other", "unknown", "h") for i in range(4)]
    return rows


def test_seeded_stratified_floor_and_corpus_id() -> None:
    """FR-1: same seed gives the same sample; floors, sources and corpus id hold."""
    pool = _pool()
    first = draw_postings(pool, size=60, seed=7)
    again = draw_postings(list(reversed(pool)), size=60, seed=7)
    other = draw_postings(pool, size=60, seed=8)
    assert [c.job_id for c in first] == [c.job_id for c in again]
    assert [c.job_id for c in first] != [c.job_id for c in other]
    assert len({c.job_id for c in first}) == len(first)

    by_family = Counter(c.role_family for c in first)
    sizes = Counter(c.role_family for c in pool)
    for family, size in sizes.items():
        assert by_family[family] >= min(10, size)
    assert by_family["other"] == 4  # the whole rare stratum: min(10, 4)

    by_source = Counter(c.source for c in first)
    assert by_source["src_big"] > by_source["src_small"] > 0
    assert 55 <= len(first) <= 65

    ids = [c.job_id for c in pool]
    assert corpus_id(ids) == corpus_id(list(reversed(ids)))
    assert corpus_id(ids) != corpus_id(ids[:-1])
    assert len(corpus_id(ids)) == 64


def test_floor_wins_over_a_small_size() -> None:
    """FR-1: when the floors alone exceed the size, every non-empty family keeps its floor."""
    first = draw_postings(_pool(), size=5, seed=1)
    assert len(first) >= 10 + 10 + 10 + 4


def test_empty_and_oversized_requests() -> None:
    """FR-1: an empty corpus gives an empty sample; a size above the corpus gives all of it."""
    assert draw_postings([], size=10, seed=1) == []
    assert len(draw_postings(_pool(), size=10_000, seed=1)) == len(_pool())
