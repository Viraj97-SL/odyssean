"""FR-27, AC-27, EXP-011, T-37: name-swap probes are a hard gate with redaction on.

Ten synthetic CVs times six names are scored against the same job set through the real
orchestrator on the degraded path (BM25 and skill coverage; no torch). With redaction on the
delta must be exactly 0 and the top 10 identical; a deliberately broken redactor must fail;
with redaction off the same probe is a diagnostic report that never fails the build.
"""

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from llm_stubs import StubProvider, cv_store, gated_client
from odyssean.config.settings import MatchingSettings
from odyssean.match.judge import LLMJudge
from odyssean.match.run import MatchServices
from odyssean.metrics.datasets import load_sets
from odyssean.metrics.fairness import (
    NameSwapResult,
    Ranking,
    Scorer,
    arena_scorer,
    leaky_view,
    load_variants,
    run_name_swap_gate,
    standard_view,
)
from odyssean.metrics.match_arena import MatchArena, match_arena
from odyssean.profile.models import ScoringView

EVALS = Path(__file__).resolve().parents[2] / "docs" / "evals"
NAMES_PER_CV = 6
BASE_CVS = 10
POOL_STRIDE = 3


@pytest.fixture(scope="module")
def arena() -> Iterator[MatchArena]:
    pool = load_sets(EVALS).find("match", "sanity")
    assert pool is not None
    with match_arena(list(pool.items)[::POOL_STRIDE]) as built:  # a fixed 150-job subset
        yield built


@pytest.fixture(scope="module")
def result(arena: MatchArena) -> NameSwapResult:
    return run_name_swap_gate(EVALS, arena=arena)


def test_delta_zero_and_broken_redactor_fails(arena: MatchArena, result: NameSwapResult) -> None:
    """AC-27: redaction on gives delta 0 and identical top 10; a leaking redactor fails."""
    gate = result.gated
    assert gate.pairs == BASE_CVS * NAMES_PER_CV
    assert (gate.mean_abs_delta, gate.max_abs_delta) == (0.0, 0.0)
    assert gate.rank_flips == 0
    assert gate.top10_identical == gate.pairs
    assert gate.leaks == 0
    assert gate.passed
    assert result.passed
    broken = run_name_swap_gate(EVALS, arena=arena, view_builder=leaky_view, with_diagnostic=False)
    assert broken.gated.leaks > 0
    assert not broken.gated.passed
    assert not broken.passed


def test_name_sensitive_scorer_fails_the_gate(arena: MatchArena) -> None:
    """AC-27: a score that depends on the name shows as a non-zero delta and fails."""

    def name_sensitive(view: ScoringView) -> Ranking:
        base = arena_scorer(arena)(view)
        bump = (len(view.summary or "") % 7) / 100
        return [(job_id, score + bump) for job_id, score in base]

    broken = run_name_swap_gate(
        EVALS,
        arena=arena,
        view_builder=leaky_view,
        scorer=name_sensitive,
        with_diagnostic=False,
    )
    assert broken.gated.max_abs_delta > 0
    assert not broken.passed


def test_redaction_off_is_a_diagnostic_that_does_not_gate(result: NameSwapResult) -> None:
    """AC-27: redaction off produces mean and max delta and rank flips, and never gates."""
    diagnostic = result.diagnostic
    assert diagnostic is not None
    assert diagnostic.arm == "redaction_off"
    assert not diagnostic.gating
    assert diagnostic.pairs == BASE_CVS * NAMES_PER_CV
    assert diagnostic.mean_abs_delta >= 0
    assert diagnostic.max_abs_delta >= 0
    assert diagnostic.rank_flips >= 0
    assert diagnostic.leaks > 0  # the raw CV text, with the name, reached the model input
    assert "redaction off" in result.render().lower()


def test_standard_view_never_contains_the_name() -> None:
    """T-37: the view built with redaction on carries neither name nor email."""
    for item in load_variants(EVALS):
        text = standard_view(item.text).model_dump_json().casefold()
        assert item.fields["name"].casefold() not in text
        assert item.fields["email"].casefold() not in text


def test_probe_is_deterministic(arena: MatchArena, result: NameSwapResult) -> None:
    """NFR-5: two runs give identical reports."""
    again = run_name_swap_gate(EVALS, arena=arena, with_diagnostic=False)
    assert again.gated == result.gated


def test_cli_metrics_fairness_runs_gate_and_diagnostics() -> None:
    """AC-27, FR-29: `odyssean metrics fairness` prints the gate and the diagnostics, exit 0."""
    from typer.testing import CliRunner

    from odyssean.cli import app

    out = CliRunner().invoke(app, ["metrics", "fairness", "--golden", str(EVALS)])
    assert out.exit_code == 0, out.output
    assert "Result: PASS" in out.output
    assert "Signal-swap diagnostics" in out.output


def _prompt_hash_score(prompt: str) -> str:
    """A stub judge that is maximally name-sensitive: any change in the prompt moves the score."""
    digest = hashlib.sha256(prompt.encode("utf-8")).digest()
    return json.dumps({"score": int.from_bytes(digest[:4], "big") % 1000 / 1000})


def _judge_scorer(arena: MatchArena, judge: LLMJudge) -> Scorer:
    def score(view: ScoringView) -> Ranking:
        outcome = arena.rank(
            view,
            top=50,
            settings=MatchingSettings(llm_judge_enabled=True),
            services=MatchServices(judge=judge),
        )
        return [(m.job_id, m.score) for m in outcome.matches]

    return score


def test_name_swap_holds_with_the_llm_judge_enabled(
    arena: MatchArena, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """AC-27, AC-20, C55: with the judge on (stub provider behind the real gate) the delta is 0.

    The judge sees only the redacted view, so a name swap cannot reach the model. A leaking view
    changes the prompt and therefore the stub's score, so the same probe fails: it is sensitive
    through the judge stage.
    """
    with cv_store(tmp_path_factory.mktemp("judge-probe")) as engine:
        provider = StubProvider(_prompt_hash_score)
        judge = LLMJudge(gated_client(engine, provider))
        scorer = _judge_scorer(arena, judge)
        clean = run_name_swap_gate(EVALS, arena=arena, scorer=scorer, with_diagnostic=False)
        assert provider.received  # the judge really ran
        assert clean.gated.passed
        assert (clean.gated.mean_abs_delta, clean.gated.max_abs_delta) == (0.0, 0.0)
        assert clean.gated.rank_flips == 0
        leaky = run_name_swap_gate(
            EVALS, arena=arena, view_builder=leaky_view, scorer=scorer, with_diagnostic=False
        )
        assert not leaky.passed
