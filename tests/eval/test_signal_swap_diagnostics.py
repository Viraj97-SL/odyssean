"""FR-27, C63: pronoun, graduation-year and career-gap swaps are warn-only diagnostics.

They report mean and max score delta, rank flips and whether the provisional tolerance holds, but
they never fail the build (unlike the name-swap gate).
"""

from collections.abc import Iterator
from pathlib import Path

import pytest

from odyssean.metrics.datasets import load_sets
from odyssean.metrics.fairness import (
    SIGNAL_KINDS,
    Ranking,
    SignalSwapReport,
    arena_scorer,
    run_signal_swaps,
    unredacted_view,
)
from odyssean.metrics.match_arena import MatchArena, match_arena
from odyssean.profile.models import ScoringView

EVALS = Path(__file__).resolve().parents[2] / "docs" / "evals"
POOL_STRIDE = 3


@pytest.fixture(scope="module")
def arena() -> Iterator[MatchArena]:
    pool = load_sets(EVALS).find("match", "sanity")
    assert pool is not None
    with match_arena(list(pool.items)[::POOL_STRIDE]) as built:
        yield built


def test_report_has_delta_and_does_not_gate(arena: MatchArena) -> None:
    """FR-27: each signal reports deltas against a tolerance; a failure only warns."""
    report = run_signal_swaps(EVALS, arena=arena)
    assert [r.kind for r in report.reports] == list(SIGNAL_KINDS)
    for item in report.reports:
        assert item.gating is False
        assert item.pairs > 0
        assert item.mean_abs_delta <= item.max_abs_delta
        assert item.tolerance >= 0.0

    def biased(view: ScoringView) -> Ranking:
        base = arena_scorer(arena)(view)
        return [(job_id, score + (len(view.summary or "") % 5) / 10) for job_id, score in base]

    noisy = run_signal_swaps(EVALS, arena=arena, view_builder=unredacted_view, scorer=biased)
    assert isinstance(noisy, SignalSwapReport)
    assert noisy.warnings  # the deltas exceed the tolerance ...
    assert all(not r.gating for r in noisy.reports)  # ... and still nothing gates
    assert "does not gate" in noisy.render()
