"""FR-34, AC-34, C66: `metrics cv-parse` and `metrics pii` report per template and gate regressions.

Both harnesses run on the committed synthetic sets with no network and no model (pdfplumber text,
the deterministic parser and the pattern redactor), and compare with a committed baseline: a
metric worse than the baseline by more than the tolerance fails.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.metrics.cv_parse_eval import CvParseReport, run_cv_parse_eval
from odyssean.metrics.pii_eval import PiiReport, run_pii_eval
from odyssean.metrics.regression import Baseline

EVALS = Path(__file__).resolve().parents[2] / "docs" / "evals"
TEMPLATES = {"single_column", "two_column", "table", "sidebar", "scanned"}


@pytest.fixture(scope="module")
def parse_report() -> CvParseReport:
    return run_cv_parse_eval(EVALS)


@pytest.fixture(scope="module")
def pii_report() -> PiiReport:
    return run_pii_eval(EVALS)


def test_cv_parse_reports_every_template_and_the_required_rates(
    parse_report: CvParseReport,
) -> None:
    """AC-34: field accuracy, list F1, hallucination and omission per template; scans refused."""
    assert set(parse_report.templates) == TEMPLATES
    for name, scores in parse_report.templates.items():
        assert scores.n > 0, name
        if name == "scanned":
            assert scores.metrics["scan_refused"] == 1.0
            continue
        for key in ("field_accuracy", "skills_f1", "hallucination_rate", "omission_rate"):
            assert 0.0 <= scores.metrics[key] <= 1.0, (name, key)


def test_pii_reports_recall_f2_and_traps_per_style(pii_report: PiiReport) -> None:
    """AC-34: PII recall and F2 against known spans, overall and per document style."""
    assert {"plain", "protected", "traps_only"} <= set(pii_report.templates)
    overall = pii_report.overall.metrics
    for key in ("recall", "direct_recall", "name_recall", "precision", "f2", "trap_fp_rate"):
        assert 0.0 <= overall[key] <= 1.0, key
    assert overall["direct_recall"] > 0.0


def test_per_template_and_regression_fails(
    parse_report: CvParseReport, pii_report: PiiReport, tmp_path: Path
) -> None:
    """AC-34: the committed baselines hold; a worse number in one template fails the gate."""
    for report, name in ((parse_report, "cv_parse"), (pii_report, "pii")):
        committed = Baseline.model_validate_json(
            (EVALS / name / "baseline.json").read_text(encoding="utf-8")
        )
        assert report.check(committed) == []
    template = "two_column"
    current = parse_report.templates[template].metrics["field_accuracy"]
    strict = Baseline(
        tolerance=0.02,
        templates={template: {"field_accuracy": min(1.0, current + 0.05)}},
    )
    failures = parse_report.check(strict)
    assert [(f.template, f.metric) for f in failures] == [(template, "field_accuracy")]
    lax = Baseline(tolerance=0.02, templates={template: {"field_accuracy": current - 0.01}})
    assert parse_report.check(lax) == []


def test_cli_exit_codes_and_determinism(
    parse_report: CvParseReport, pii_report: PiiReport, tmp_path: Path
) -> None:
    """AC-34: the commands print the report and exit 1 on a regression; two runs are equal."""
    assert run_cv_parse_eval(EVALS).model_dump_json() == parse_report.model_dump_json()
    assert run_pii_eval(EVALS).model_dump_json() == pii_report.model_dump_json()
    runner = CliRunner()
    impossible = tmp_path / "impossible.json"
    impossible.write_text(
        '{"tolerance": 0.0, "templates": {"plain": {"recall": 1.5}, '
        '"single_column": {"field_accuracy": 1.5}}}',
        encoding="utf-8",
    )
    for command in ("cv-parse", "pii"):
        args = ["metrics", command, "--golden", str(EVALS)]
        ok = runner.invoke(app, args)
        assert ok.exit_code == 0, ok.output
        bad = runner.invoke(app, [*args, "--baseline", str(impossible)])
        assert bad.exit_code == 1, bad.output
        assert "FAIL" in bad.output
