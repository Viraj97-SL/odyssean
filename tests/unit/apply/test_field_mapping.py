"""FR-11 (AC-11), A30: global one-to-one assignment with a margin rule."""

from itertools import permutations

from hypothesis import given
from hypothesis import strategies as st

from atalanta.apply.mapping.assign import (
    REASON_AMBIGUOUS,
    REASON_NO_RULE,
    assign,
    optimal_assignment,
)

SCORE = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)


def _brute_force_best(matrix: list[list[float]]) -> float:
    rows, cols = len(matrix), len(matrix[0])
    best = 0.0
    if rows <= cols:
        for chosen in permutations(range(cols), rows):
            best = max(best, sum(matrix[r][c] for r, c in enumerate(chosen)))
    else:
        for chosen in permutations(range(rows), cols):
            best = max(best, sum(matrix[r][c] for c, r in enumerate(chosen)))
    return best


@given(
    st.integers(min_value=1, max_value=5).flatmap(
        lambda n: st.integers(min_value=1, max_value=5).flatmap(
            lambda m: st.lists(st.lists(SCORE, min_size=m, max_size=m), min_size=n, max_size=n)
        )
    )
)
def test_optimal_vs_bruteforce(matrix: list[list[float]]) -> None:
    """AC-11: the solver's total equals the brute-force optimum and is one-to-one."""
    chosen = optimal_assignment(matrix)
    used = [c for c in chosen if c is not None]
    assert len(used) == len(set(used)) == min(len(matrix), len(matrix[0]))
    total = sum(matrix[r][c] for r, c in enumerate(chosen) if c is not None)
    assert abs(total - _brute_force_best(matrix)) < 1e-9


def test_global_assignment_beats_greedy() -> None:
    """AC-11: an early field does not steal the key a better-matching later field needs."""
    scores = {
        "name": {"full_name": 0.8, "first_name": 0.2},
        "first": {"first_name": 0.95, "full_name": 0.3},
    }
    mapped = assign(scores)
    assert mapped["name"].key == "full_name"
    assert mapped["first"].key == "first_name"


def test_ambiguous_name_unmapped() -> None:
    """AC-11: a field with two equally plausible keys is unmapped, not best-guessed."""
    scores = {
        "name": {"first_name": 0.7, "last_name": 0.7},
        "email": {"email": 0.95},
    }
    mapped = assign(scores)
    assert mapped["name"].key is None
    assert mapped["name"].reason == REASON_AMBIGUOUS
    assert mapped["email"].key == "email"


def test_two_fields_competing_for_one_key_are_both_unmapped() -> None:
    """AC-11: two fields with the same claim on a key must not both (or either) get it."""
    mapped = assign({"a": {"email": 0.9}, "b": {"email": 0.9}})
    assert {m.reason for m in mapped.values()} == {REASON_AMBIGUOUS}


def test_clear_winner_over_a_weaker_competitor_is_mapped() -> None:
    """AC-11: a margin-clear win is kept; only the loser is left without a key."""
    mapped = assign({"a": {"email": 0.95}, "b": {"email": 0.6}})
    assert mapped["a"].key == "email"
    assert mapped["b"].key is None


def test_no_candidate_above_min_score_is_no_rule() -> None:
    """AC-11: a hobby question has no rule, so it is unmapped with reason no_rule."""
    mapped = assign({"hobby": {"first_name": 0.2}, "x": {}})
    assert mapped["hobby"].reason == REASON_NO_RULE
    assert mapped["x"].reason == REASON_NO_RULE


def test_empty_form_maps_nothing() -> None:
    """Edge: no fields, and fields with no scored keys at all."""
    assert assign({}) == {}
    assert assign({"a": {}})["a"].key is None


@given(
    st.dictionaries(
        st.sampled_from(["f1", "f2", "f3", "f4", "f5"]),
        st.dictionaries(st.sampled_from(["k1", "k2", "k3", "k4"]), SCORE, max_size=4),
        max_size=5,
    )
)
def test_no_key_is_used_twice_and_every_field_is_reported(
    scores: dict[str, dict[str, float]],
) -> None:
    """AC-11 (hypothesis): one-to-one, every field present, mapped scores meet the minimum."""
    mapped = assign(scores)
    assert set(mapped) == set(scores)
    keys = [m.key for m in mapped.values() if m.key is not None]
    assert len(keys) == len(set(keys))
    assert all(m.score is not None and m.score >= 0.5 for m in mapped.values() if m.key)
