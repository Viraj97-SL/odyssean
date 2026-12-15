"""FR-19, AC-19: judge calibration metrics match hand-computed values (and sklearn if present)."""

import random

import pytest

from odyssean.evals.judge_calibration import (
    calibrate,
    collapse,
    confusion_matrix,
    mean_bias,
    score_to_grade,
    weighted_kappa,
)

RESAMPLES = 300
# Hand-computed (see the derivations in the test bodies): 8 pairs, human vs judge grades.
HUMAN = [0, 0, 1, 1, 2, 2, 3, 3]
JUDGE = [0, 1, 1, 1, 2, 3, 3, 3]


def _skewed() -> tuple[list[int], list[int]]:
    """A 2x2 table on 100 pairs: both relevant 80, human only 10, judge only 5, neither 5."""
    human = [3] * 80 + [3] * 10 + [0] * 5 + [0] * 5
    judge = [3] * 80 + [0] * 10 + [3] * 5 + [0] * 5
    return human, judge


def test_kappa_pabak_weighted_bias_known_values() -> None:
    """FR-19: kappa, PABAK, weighted kappa and bias equal the hand-computed numbers."""
    # Weighted kappa: row marginals are all 2, column marginals are 1, 3, 1, 3 (n = 8).
    # Linear: observed 2/3, expected 10/3, kappa 1 - 0.2 = 0.8. Quadratic: 2/9 and 20/9, kappa 0.9.
    assert weighted_kappa(HUMAN, JUDGE, "linear") == pytest.approx(0.8)
    assert weighted_kappa(HUMAN, JUDGE, "quadratic") == pytest.approx(0.9)
    # Bias: judge sum 14, human sum 12, so +2/8.
    assert mean_bias(HUMAN, JUDGE) == pytest.approx(0.25)
    # Collapsed 2x2: po = 0.85, pe = 0.9*0.85 + 0.1*0.15 = 0.78, kappa = 0.07/0.22, PABAK = 0.7.
    human, judge = _skewed()
    result = calibrate(human, judge, seed=1, resamples=RESAMPLES)
    assert result.n == 100
    assert result.kappa.value == pytest.approx(0.07 / 0.22)
    assert result.pabak.value == pytest.approx(0.7)
    # Bias: the judge is +3 on five pairs and -3 on ten, so (15 - 30) / 100.
    assert result.bias.value == pytest.approx(-0.15)
    for est in (result.kappa, result.pabak, result.kappa_linear, result.kappa_quadratic):
        assert est.low <= est.value <= est.high
        assert est.n == 100


def test_confusion_matrix_counts_human_rows_judge_columns() -> None:
    """FR-19: the matrix has the human grade in rows and the judge grade in columns."""
    matrix = confusion_matrix(HUMAN, JUDGE)
    assert matrix == [[1, 1, 0, 0], [0, 2, 0, 0], [0, 0, 1, 1], [0, 0, 0, 2]]
    assert sum(map(sum, matrix)) == len(HUMAN)


def test_perfect_and_degenerate_agreement() -> None:
    """FR-19: identical grades give 1 everywhere; one shared class is total agreement."""
    same = calibrate(HUMAN, HUMAN, seed=1, resamples=RESAMPLES)
    assert (same.kappa.value, same.pabak.value) == (1.0, 1.0)
    assert (same.kappa_linear.value, same.kappa_quadratic.value) == (1.0, 1.0)
    assert (same.kappa.low, same.kappa.high) == (1.0, 1.0)
    assert same.bias.value == 0.0
    flat = calibrate([2, 2, 2], [3, 3, 3], seed=1, resamples=RESAMPLES)
    assert flat.kappa.value == 1.0
    assert flat.bias.value == pytest.approx(1.0)


def test_intervals_are_seeded_and_narrow_with_more_data() -> None:
    """FR-19: the same seed gives the same interval; more pairs give a narrower one."""
    human, judge = _skewed()
    a = calibrate(human, judge, seed=5, resamples=RESAMPLES)
    b = calibrate(human, judge, seed=5, resamples=RESAMPLES)
    assert a == b
    small = calibrate(human[::10] + human[:1], judge[::10] + judge[:1], seed=5, resamples=RESAMPLES)
    assert (small.kappa.high - small.kappa.low) > (a.kappa.high - a.kappa.low)


def test_score_to_grade_and_collapse() -> None:
    """FR-19: round(3 * score) with the pre-registered boundaries; 2 and 3 are relevant."""
    cases = [(0.0, 0), (1 / 6 - 1e-9, 0), (0.17, 1), (0.49, 1), (0.5, 2), (0.83, 2), (5 / 6, 3),
             (1.0, 3)]  # fmt: skip
    for score, grade in cases:
        assert score_to_grade(score) == grade, score
    assert [collapse(g) for g in (0, 1, 2, 3)] == [0, 0, 1, 1]


def test_bad_inputs_are_refused() -> None:
    """FR-19: unequal lengths, no pairs, or grades outside 0 to 3 raise."""
    with pytest.raises(ValueError, match="same pairs"):
        confusion_matrix([0, 1], [0])
    with pytest.raises(ValueError, match="at least one"):
        mean_bias([], [])
    with pytest.raises(ValueError, match="0 to 3"):
        confusion_matrix([4], [0])


def test_matches_sklearn_when_installed() -> None:
    """FR-19: optional cross-check of Cohen's and weighted kappa against scikit-learn."""
    metrics = pytest.importorskip("sklearn.metrics")
    rng = random.Random(11)  # noqa: S311 - seeded test data, not security
    human = [rng.randrange(4) for _ in range(120)]
    judge = [h if rng.random() < 0.6 else rng.randrange(4) for h in human]
    result = calibrate(human, judge, seed=1, resamples=50)
    assert result.kappa.value == pytest.approx(
        metrics.cohen_kappa_score([collapse(g) for g in human], [collapse(g) for g in judge])
    )
    assert result.kappa_linear.value == pytest.approx(
        metrics.cohen_kappa_score(human, judge, weights="linear")
    )
    assert result.kappa_quadratic.value == pytest.approx(
        metrics.cohen_kappa_score(human, judge, weights="quadratic")
    )
