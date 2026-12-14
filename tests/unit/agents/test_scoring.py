"""FR-12, AC-12: unbiased pass@k and pass^k estimators."""

from math import comb

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.agents.scoring import ScoreReport, pass_at_k, pass_pow_k, score_trials


def test_pass_at_k_pass_pow_k_known_values() -> None:
    """AC-12: n=10, c=7, k=3."""
    assert pass_at_k(10, 7, 3) == pytest.approx(1 - comb(3, 3) / comb(10, 3))
    assert pass_pow_k(10, 7, 3) == pytest.approx(comb(7, 3) / comb(10, 3))
    assert pass_at_k(10, 7, 3) == pytest.approx(119 / 120)
    assert pass_pow_k(10, 7, 3) == pytest.approx(35 / 120)
    assert pass_at_k(4, 1, 1) == pytest.approx(0.25)
    assert pass_pow_k(4, 1, 1) == pytest.approx(0.25)


def test_edge_cases() -> None:
    assert pass_at_k(10, 0, 3) == 0.0
    assert pass_pow_k(10, 0, 3) == 0.0
    assert pass_at_k(10, 10, 3) == 1.0
    assert pass_pow_k(10, 10, 3) == 1.0
    assert pass_at_k(5, 1, 5) == 1.0  # k == n: any success counts
    assert pass_pow_k(5, 4, 5) == 0.0  # k == n: needs every trial to pass
    assert pass_at_k(5, 4, 2) == 1.0  # fewer failures than k


@pytest.mark.parametrize(("n", "c", "k"), [(3, 1, 4), (0, 0, 1), (5, 6, 1), (5, -1, 1), (5, 1, 0)])
def test_invalid_arguments_refused(n: int, c: int, k: int) -> None:
    with pytest.raises(ValueError, match=r"at least|must"):
        pass_at_k(n, c, k)
    with pytest.raises(ValueError, match=r"at least|must"):
        pass_pow_k(n, c, k)


@st.composite
def _trials(draw: st.DrawFn) -> tuple[int, int, int]:
    n = draw(st.integers(min_value=1, max_value=40))
    return n, draw(st.integers(min_value=0, max_value=n)), draw(st.integers(1, n))


@given(_trials())
def test_bounds_and_ordering(trial: tuple[int, int, int]) -> None:
    n, c, k = trial
    at, pow_ = pass_at_k(n, c, k), pass_pow_k(n, c, k)
    assert 0.0 <= pow_ <= at + 1e-12
    assert at <= 1.0 + 1e-12


@given(_trials())
def test_monotone_in_successes_and_k(trial: tuple[int, int, int]) -> None:
    n, c, k = trial
    if c < n:
        assert pass_at_k(n, c, k) <= pass_at_k(n, c + 1, k) + 1e-12
        assert pass_pow_k(n, c, k) <= pass_pow_k(n, c + 1, k) + 1e-12
    if k < n:
        assert pass_at_k(n, c, k) <= pass_at_k(n, c, k + 1) + 1e-12
        assert pass_pow_k(n, c, k) >= pass_pow_k(n, c, k + 1) - 1e-12


@given(_trials())
def test_k1_equals_success_rate(trial: tuple[int, int, int]) -> None:
    n, c, _ = trial
    assert pass_at_k(n, c, 1) == pytest.approx(c / n)
    assert pass_pow_k(n, c, 1) == pytest.approx(c / n)


def test_score_trials_reports_k_1_3_n() -> None:
    report = score_trials([True] * 7 + [False] * 3)
    assert isinstance(report, ScoreReport)
    assert (report.n, report.successes) == (10, 7)
    assert [s.k for s in report.scores] == [1, 3, 10]
    assert report.scores[1].pass_at_k == pytest.approx(119 / 120)
    assert report.scores[1].pass_pow_k == pytest.approx(35 / 120)


def test_score_trials_small_n_drops_unreachable_k() -> None:
    report = score_trials([True, False])
    assert [s.k for s in report.scores] == [1, 2]
    with pytest.raises(ValueError, match=r"at least|must"):
        score_trials([])
