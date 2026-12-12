"""FR-37/FR-44 (R-04): Wilson and bootstrap intervals, fixed-weight index, Mann-Kendall."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from atalanta.snapshot.stats import (
    MK_MIN_WEEKS,
    bootstrap_median_interval,
    fixed_weight_index,
    mann_kendall,
    percentile,
    wilson_interval,
)


def test_wilson_known_value() -> None:
    """R-04: 50 of 100 gives about (0.404, 0.596) at 95%."""
    bounds = wilson_interval(50, 100)
    assert bounds is not None
    low, high = bounds
    assert low == pytest.approx(0.4038, abs=1e-3)
    assert high == pytest.approx(0.5962, abs=1e-3)


def test_wilson_edges_and_empty() -> None:
    assert wilson_interval(0, 0) is None
    none_yes = wilson_interval(0, 30)
    assert none_yes is not None
    assert none_yes[0] == 0.0
    assert 0 < none_yes[1] < 0.2
    all_yes = wilson_interval(30, 30)
    assert all_yes is not None
    assert all_yes[1] == 1.0
    assert all_yes[0] > 0.8


@given(st.integers(0, 500), st.integers(1, 500))
def test_wilson_contains_proportion(k: int, n: int) -> None:
    k = min(k, n)
    interval = wilson_interval(k, n)
    assert interval is not None
    low, high = interval
    assert 0.0 <= low <= k / n <= high <= 1.0


def test_percentile_linear_interpolation() -> None:
    assert percentile([10.0, 20.0, 30.0, 40.0], 50) == 25.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 0) == 10.0
    assert percentile([5.0], 75) == 5.0


def test_bootstrap_interval_is_seeded_and_brackets_median() -> None:
    values = [float(v) for v in range(40_000, 80_000, 1_000)]
    first = bootstrap_median_interval(values, seed=7)
    assert first == bootstrap_median_interval(values, seed=7)
    assert first is not None
    assert first[0] <= percentile(values, 50) <= first[1]
    assert bootstrap_median_interval([], seed=7) is None


def test_fixed_weight_index_removes_source_mix_change() -> None:
    """R-04 D: holding base-period source weights fixed, a mix shift alone moves nothing."""
    # Source a always 10% senior, b always 50%; the mix changes from 50/50 to 90/10.
    values = {"a": [0.1, 0.1], "b": [0.5, 0.5]}
    index = fixed_weight_index(values, base_counts={"a": 50, "b": 50})
    assert index == pytest.approx([0.3, 0.3])


def test_fixed_weight_index_renormalises_over_missing_source() -> None:
    values: dict[str, list[float | None]] = {"a": [0.1, 0.1], "b": [0.5, None]}
    index = fixed_weight_index(values, base_counts={"a": 50, "b": 50})
    assert index == pytest.approx([0.3, 0.1])


def test_mann_kendall_needs_enough_weeks() -> None:
    assert mann_kendall([1.0, 2.0, 3.0, 4.0, 5.0]) is None
    assert MK_MIN_WEEKS == 6


def test_mann_kendall_detects_monotone_increase() -> None:
    result = mann_kendall([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])
    assert result is not None
    assert result.direction == "rising"
    assert result.tau == pytest.approx(1.0)
    assert result.p_value < 0.01
    assert result.significant


def test_mann_kendall_flat_and_noisy_is_not_significant() -> None:
    result = mann_kendall([3.0, 1.0, 4.0, 1.0, 5.0, 2.0, 4.0, 3.0])
    assert result is not None
    assert not result.significant
    flat = mann_kendall([2.0] * 8)
    assert flat is not None
    assert flat.direction == "flat"
    assert flat.p_value == 1.0


def test_mann_kendall_skips_missing_weeks() -> None:
    series: list[float | None] = [1.0, None, 2.0, 3.0, None, 4.0, 5.0, 6.0]
    result = mann_kendall(series)
    assert result is not None
    assert result.n == 6
