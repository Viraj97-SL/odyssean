"""FR-29 (AC-29), A57: `odyssean metrics apply-map` replays the 20 mock forms deterministically.

Offline and browser-free: the forms are the committed localhost mock ATS fixtures.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.apply.models import FormField
from odyssean.cli import app
from odyssean.metrics.apply_map import ApplyMapError, ApplyMapReport, run_apply_map

ROOT = Path(__file__).resolve().parents[2]
FORMS = ROOT / "tests" / "fixtures" / "apply"
BASELINE = ROOT / "docs" / "evals" / "apply_map" / "baseline.json"
runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)


def _invoke(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, ["metrics", "apply-map", *args])
    return result.exit_code, result.output


def _answer_everything(field: FormField) -> str | None:
    return "a drafted answer"


def test_deterministic_and_regression_exit(tmp_path: Path) -> None:
    """AC-29: fixed seed gives identical reports; per-ATS metrics with CIs; regression exits 1."""
    first = run_apply_map(FORMS, seed=3)
    second = run_apply_map(FORMS, seed=3)
    assert first.model_dump_json() == second.model_dump_json()
    assert first.snapshots >= 20
    assert set(first.forms) == {"greenhouse", "lever", "ashby"}

    arm = first.arms["deterministic"]
    assert arm.status == "measured"
    assert arm.overall is not None
    assert set(arm.per_ats) == {"greenhouse", "lever", "ashby"}
    for metrics in (arm.overall, *arm.per_ats.values()):
        for metric in (
            metrics.accuracy,
            metrics.unmapped_rate,
            metrics.wrong_fill_rate,
            metrics.required_field_coverage,
        ):
            assert metric.value is not None
            assert metric.ci95 is not None
            assert metric.ci95[0] <= metric.value <= metric.ci95[1]
        assert metrics.read_back_mismatch_rate is None  # not measured without a browser
    assert arm.overall.wrong_fill_rate.value == 0.0  # the rules never guess wrong on the packs

    assert first.arms["deterministic_plus_llm"].status == "not_run"

    out = tmp_path / "report"
    code, output = _invoke("--forms", str(FORMS), "--seed", "3", "--out", str(out))
    assert code == 0, output
    written = ApplyMapReport.model_validate_json((out / "apply_map.json").read_text("utf-8"))
    assert written == first

    code, output = _invoke("--forms", str(FORMS), "--seed", "3", "--baseline", str(BASELINE))
    assert code == 0, output  # the committed baseline holds

    doctored = json.loads(BASELINE.read_text("utf-8"))
    doctored["accuracy"]["overall"] = 1.0
    doctored["tolerance"] = 0.0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(doctored), encoding="utf-8")
    code, output = _invoke("--forms", str(FORMS), "--baseline", str(bad))
    assert code == 1
    assert "accuracy" in output

    mine = tmp_path / "mine.json"
    code, output = _invoke("--forms", str(FORMS), "--write-baseline", str(mine))
    assert code == 0, output
    code, output = _invoke("--forms", str(FORMS), "--baseline", str(mine))
    assert code == 0, output


def test_llm_arm_is_reported_separately() -> None:
    """EXP-013: a configured answerer adds a second arm; the deterministic arm is unchanged."""
    plain = run_apply_map(FORMS)
    with_llm = run_apply_map(FORMS, answerer=_answer_everything)
    assert with_llm.arms["deterministic"] == plain.arms["deterministic"]
    arm = with_llm.arms["deterministic_plus_llm"]
    assert arm.status == "measured"
    assert arm.overall is not None
    det = with_llm.arms["deterministic"].overall
    assert det is not None
    assert arm.overall.required_field_coverage.value is not None
    assert det.required_field_coverage.value is not None
    assert arm.overall.required_field_coverage.value != det.required_field_coverage.value
    # an answerer that answers everything is penalised where the truth says abstain or skip
    assert arm.overall.wrong_fill_rate.value is not None
    assert arm.overall.wrong_fill_rate.value > 0.0


def test_too_few_snapshots_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ApplyMapError, match="at least 20"):
        run_apply_map(tmp_path)
    code, output = _invoke("--forms", str(tmp_path))
    assert code == 1
    assert "at least 20" in output
