"""FR-33, AC-33, C64: `metrics match` is deterministic and gates on the committed baseline.

The harness ranks the three personas' posting pools through the real orchestrator on the degraded
path and scores them against the grades, which here are the synthetic sanity grades (no frozen
silver set exists yet). It reports nDCG@10, P@10, Recall@50, MAP, LLM calls and cost with
bootstrap CIs, compares with a BM25-only arm using a paired bootstrap, and fails when nDCG@10
falls below the committed baseline minus the tolerance.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.metrics.match_eval import (
    GateBaseline,
    MatchEvalReport,
    run_match_eval,
)

EVALS = Path(__file__).resolve().parents[2] / "docs" / "evals"
SEED = 7
RESAMPLES = 100
METRICS = ("ndcg@10", "p@10", "recall@50", "map")


@pytest.fixture(scope="module")
def report() -> MatchEvalReport:
    return run_match_eval(EVALS, seed=SEED, resamples=RESAMPLES)


def test_report_has_metrics_cis_and_the_silver_statement(report: MatchEvalReport) -> None:
    """AC-33: four metrics with 95% CIs, calls and cost, and the 'vs silver labels' wording."""
    assert [m.name for m in report.metrics] == list(METRICS)
    for metric in report.metrics:
        assert metric.ci95 is not None
        assert metric.ci95[0] <= metric.value <= metric.ci95[1]
    assert report.llm_calls == 0
    assert report.llm_cost_usd == 0.0
    text = report.render()
    assert "vs silver labels" in text
    assert "kappa" in text.lower()
    assert "pabak" in text.lower()


def test_paired_comparison_against_the_bm25_arm(report: MatchEvalReport) -> None:
    """AC-33: each metric has a paired delta with CI and p-value against the baseline arm."""
    assert [p.name for p in report.paired] == list(METRICS)
    for pair in report.paired:
        assert pair.ci95[0] <= pair.delta <= pair.ci95[1]
        assert 0.0 <= pair.p_value <= 1.0


def test_deterministic_and_threshold_exit(report: MatchEvalReport) -> None:
    """AC-33: two runs with one seed are identical; nDCG@10 below baseline minus tolerance fails."""
    again = run_match_eval(EVALS, seed=SEED, resamples=RESAMPLES)
    assert again.model_dump_json() == report.model_dump_json()
    value = next(m.value for m in report.metrics if m.name == "ndcg@10")
    same = GateBaseline(ndcg_at_10=value, tolerance=0.02)
    assert report.check(same).passed
    assert report.check(GateBaseline(ndcg_at_10=value + 0.021, tolerance=0.02)).passed is False
    assert report.check(GateBaseline(ndcg_at_10=value + 0.019, tolerance=0.02)).passed


def test_cli_exits_non_zero_below_the_committed_baseline(
    tmp_path: Path, report: MatchEvalReport
) -> None:
    """AC-33: `odyssean metrics match` exits non-zero when the gate fails."""
    value = next(m.value for m in report.metrics if m.name == "ndcg@10")
    baseline = tmp_path / "baseline.json"
    runner = CliRunner()
    args = ["metrics", "match", "--golden", str(EVALS), "--seed", str(SEED)]
    args += ["--resamples", str(RESAMPLES), "--baseline", str(baseline)]
    baseline.write_text(f'{{"ndcg_at_10": {value + 0.5}, "tolerance": 0.02}}', encoding="utf-8")
    failed = runner.invoke(app, args)
    assert failed.exit_code == 1
    assert "FAIL" in failed.output
    baseline.write_text(f'{{"ndcg_at_10": {value}, "tolerance": 0.02}}', encoding="utf-8")
    passed = runner.invoke(app, args)
    assert passed.exit_code == 0
    assert "vs silver labels" in passed.output


def test_committed_baseline_gate_passes(report: MatchEvalReport) -> None:
    """AC-33: the committed `docs/evals/match/baseline.json` holds for the current code."""
    committed = GateBaseline.model_validate_json(
        (EVALS / "match" / "baseline.json").read_text(encoding="utf-8")
    )
    assert report.check(committed).passed
