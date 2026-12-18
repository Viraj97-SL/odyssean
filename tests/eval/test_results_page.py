"""FR-59 / AC-59: docs/evals/RESULTS.md is generated from frozen results and never invented."""

from __future__ import annotations

import json
import re
from pathlib import Path

from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.evals.prereg import decision_rule_hash
from odyssean.evals.results_page import NOT_RUN, render_results_page

ROOT = Path(__file__).resolve().parents[2]
EXP_DIR = ROOT / "docs" / "experiments"
EVALS = ROOT / "docs" / "evals"
COMMITTED = EVALS / "RESULTS.md"


def test_generated_equals_committed() -> None:
    """AC-59: the committed page equals the generator output for the committed results."""
    generated = render_results_page(EVALS, EXP_DIR)
    assert COMMITTED.read_text(encoding="utf-8").replace("\r\n", "\n") == generated, (
        "docs/evals/RESULTS.md is stale: run `odyssean eval report`"
    )


FROZEN = "Frozen results:"


def test_every_preregistered_exp_listed_not_run_without_results() -> None:
    """Every SPEC-005 EXP is listed; one without frozen results says 'not run yet' and why."""
    page = render_results_page(EVALS, EXP_DIR)
    exps = sorted(
        p.stem
        for p in EXP_DIR.glob("EXP-*.md")
        if "SPEC-005" in p.read_text(encoding="utf-8")[:900]
    )
    assert {"EXP-019", "EXP-020", "EXP-021", "EXP-022"} <= set(exps)
    for exp in exps:
        section = page.split(f"## {exp}", 1)[1].split("\n## ", 1)[0]
        if FROZEN in section:
            assert NOT_RUN not in section, f"{exp} has frozen results but says {NOT_RUN!r}"
            continue
        assert NOT_RUN in section
        assert "needs" in section
        assert not re.search(r"\d\.\d", section), f"{exp}: no decimal figure without results"


def _write_exp(exp_dir: Path) -> str:
    exp_dir.mkdir(parents=True)
    text = (
        "# EXP-900: A test experiment\n| Field | Value |\n|---|---|\n"
        "| Status | Pre-registered (not run) |\n| Stage | match |\n"
        "| Related | SPEC-005 FR-15 |\n\n## Question\nq\n\n"
        "## Metrics and decision rule (fixed before running)\nRule text.\n\n## Results\nnone\n"
    )
    (exp_dir / "EXP-900.md").write_text(text, encoding="utf-8")
    return text


def test_frozen_results_are_rendered_with_their_source(tmp_path: Path) -> None:
    """A results file is linked, hash-checked against the rule, and only its numbers appear."""
    evals, exp_dir = tmp_path / "evals", tmp_path / "experiments"
    text = _write_exp(exp_dir)
    results = evals / "match" / "results"
    results.mkdir(parents=True)
    data = {
        "manifest": {"decision_rule_hash": decision_rule_hash(text)},
        "metrics": {"ndcg_at_10": 0.5},
    }
    (results / "EXP-900.json").write_text(json.dumps(data), encoding="utf-8")
    page = render_results_page(evals, exp_dir)
    assert NOT_RUN not in page.split("## EXP-900", 1)[1]
    assert "match/results/EXP-900.json" in page
    assert "rule hash matches" in page
    assert "ndcg_at_10" in page
    assert "0.5" in page


def test_changed_rule_after_results_is_flagged(tmp_path: Path) -> None:
    """A results file whose recorded rule hash no longer matches is reported, not hidden."""
    evals, exp_dir = tmp_path / "evals", tmp_path / "experiments"
    _write_exp(exp_dir)
    results = evals / "match" / "results"
    results.mkdir(parents=True)
    (results / "EXP-900.json").write_text(
        json.dumps({"manifest": {"decision_rule_hash": "0" * 64}}), encoding="utf-8"
    )
    assert "RULE CHANGED" in render_results_page(evals, exp_dir)


def test_report_command_writes_and_checks(tmp_path: Path) -> None:
    """`eval report` writes the page; `--check` fails on a stale file."""
    exp_dir = tmp_path / "experiments"
    _write_exp(exp_dir)
    evals = tmp_path / "evals"
    evals.mkdir()
    out = evals / "RESULTS.md"
    args = ["eval", "report", "--evals-root", str(evals), "--experiments", str(exp_dir)]
    runner = CliRunner()
    assert runner.invoke(app, [*args, "--output", str(out)]).exit_code == 0
    assert runner.invoke(app, [*args, "--output", str(out), "--check"]).exit_code == 0
    out.write_text("stale\n", encoding="utf-8")
    assert runner.invoke(app, [*args, "--output", str(out), "--check"]).exit_code == 1
