"""FR-34 (AC-34), T75: `atalanta metrics baseline` writes JSON and Markdown with pinned inputs."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from atalanta.cli import app
from atalanta.metrics.baseline import BaselineReport, report_fingerprint

EVALS = Path(__file__).resolve().parents[2] / "docs" / "evals"
runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ATALANTA_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)


def _invoke(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, ["metrics", "baseline", *args])
    return result.exit_code, result.output


def test_baseline_writes_json_and_markdown(tmp_path: Path) -> None:
    """AC-34: both files are written and the report names its seed, command and datasets."""
    out = tmp_path / "out"
    code, output = _invoke("--golden", str(EVALS), "--seed", "4", "--out", str(out))
    assert code == 0, output
    report = BaselineReport.model_validate_json((out / "baseline.json").read_text("utf-8"))
    assert report.pinned.seed == 4
    assert "metrics baseline" in report.pinned.command
    assert "--seed 4" in report.pinned.command
    markdown = (out / "baseline.md").read_text("utf-8")
    assert "vs silver labels" in markdown
    assert "baseline.json" in output


def test_baseline_twice_gives_identical_numbers(tmp_path: Path) -> None:
    """AC-34: two runs with one seed agree on every non-timing number."""
    first, second = tmp_path / "one", tmp_path / "two"
    assert _invoke("--golden", str(EVALS), "--seed", "9", "--out", str(first))[0] == 0
    assert _invoke("--golden", str(EVALS), "--seed", "9", "--out", str(second))[0] == 0
    loaded = [
        BaselineReport.model_validate_json((d / "baseline.json").read_text("utf-8"))
        for d in (first, second)
    ]
    assert report_fingerprint(loaded[0]) == report_fingerprint(loaded[1])


def test_baseline_reports_sanity_accuracy_from_answers(tmp_path: Path) -> None:
    """TEST_STRATEGY 5.2 step 5: per-labeller sanity accuracy appears, apart from the metrics."""
    answers = tmp_path / "answers.json"
    answers.write_text(
        json.dumps({"attributes.seniority": {"model-a": {"attributes-sanity-001": "intern"}}}),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    code, output = _invoke(
        "--golden", str(EVALS), "--out", str(out), "--sanity-answers", str(answers)
    )
    assert code == 0, output
    report = BaselineReport.model_validate_json((out / "baseline.json").read_text("utf-8"))
    row = report.sanity_accuracy[0]
    assert (row.labeller, row.correct, row.answered) == ("model-a", 1, 1)
    assert row.accuracy < 0.1  # one right answer out of 28 items
    assert "model-a" in (out / "baseline.md").read_text("utf-8")


def test_missing_golden_directory_is_a_usage_error(tmp_path: Path) -> None:
    """FR-34: a golden directory that does not exist exits 2 and says so."""
    code, output = _invoke("--golden", str(tmp_path / "nope"), "--out", str(tmp_path / "o"))
    assert code == 2
    assert "not found" in output


def test_bad_answers_file_is_a_usage_error(tmp_path: Path) -> None:
    """FR-34: a malformed answers file exits 2 without a traceback."""
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    code, output = _invoke(
        "--golden", str(EVALS), "--out", str(tmp_path / "o"), "--sanity-answers", str(bad)
    )
    assert code == 2
    assert "answers" in output
