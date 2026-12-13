"""NFR-1, C88: CV and matching performance budgets. Report-only: nothing here fails on a slow run.

The default run exercises the harness at a small size (structure, determinism of the report, no
budget assertions). `pytest -m perf` runs the full measurements and prints and writes a JSON
report; an over-budget figure is a warning in that report, not a test failure, until EXP-009 and
EXP-010 replace the provisional targets.
"""

import json
import warnings
from itertools import count
from pathlib import Path

import pytest
from cvgen.generate import write_persona

from odyssean.config.settings import Settings
from odyssean.metrics.perf_cv import (
    BUDGETS,
    CvPerfReport,
    Timing,
    measure_match,
    measure_parse_and_redaction,
    measure_ui_page,
    summarise,
    timed,
)
from odyssean.metrics.personas import PERSONAS

SMOKE_JOBS = 40
FULL_JOBS = 20_000


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def _emit(report: CvPerfReport, tmp_path: Path) -> None:
    (tmp_path / "perf_cv.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    print(json.dumps(json.loads(report.model_dump_json()), indent=2))  # noqa: T201
    for line in report.over_budget:
        warnings.warn(f"NFR-1 over budget (report only): {line}", stacklevel=2)


def test_timed_records_seconds_budget_and_overrun() -> None:
    """The timing helper uses the injected clock and flags an overrun without raising."""
    ticks = count()
    fast = timed("x", 10.0, lambda: None, clock=lambda: next(ticks) * 4.0)
    assert (fast.seconds, fast.budget_seconds, fast.within_budget) == (4.0, 10.0, True)
    slow = timed("y", 3.0, lambda: None, clock=lambda: next(ticks) * 4.0)
    assert slow.within_budget is False


def test_budgets_are_the_nfr1_figures() -> None:
    assert BUDGETS == {
        "cv_parse": 30.0,
        "redaction": 10.0,
        "match_cold": 180.0,
        "match_warm": 60.0,
        "ui_page": 0.5,
    }


def test_summarise_lists_only_over_budget_timings() -> None:
    report = summarise(
        [
            Timing(name="a", seconds=1.0, budget_seconds=2.0, within_budget=True, note=""),
            Timing(name="b", seconds=5.0, budget_seconds=2.0, within_budget=False, note=""),
        ]
    )
    assert len(report.over_budget) == 1
    assert report.over_budget[0].startswith("b:")


def test_harness_smoke_parse_redaction_and_ui(tmp_path: Path) -> None:
    """The measurements run end to end on a synthetic persona and produce one timing each."""
    pdf = write_persona(PERSONAS[0], tmp_path / "cv").pdf
    settings = _settings(tmp_path)
    parse, redaction = measure_parse_and_redaction(settings, pdf)
    ui = measure_ui_page(settings)
    assert (parse.name, redaction.name, ui.name) == ("cv_parse", "redaction", "ui_page")
    assert all(t.seconds >= 0 for t in (parse, redaction, ui))


def test_harness_smoke_match(tmp_path: Path) -> None:
    pytest.importorskip("bm25s", reason="the matching retriever needs the ml extra")
    pdf = write_persona(PERSONAS[0], tmp_path / "cv").pdf
    cold, warm = measure_match(_settings(tmp_path), pdf, SMOKE_JOBS)
    assert (cold.name, warm.name) == ("match_cold", "match_warm")


@pytest.mark.perf
def test_nfr1_cv_budgets(tmp_path: Path) -> None:
    """NFR-1 (report only): 2-page CV parse < 30 s, redaction < 10 s, UI page < 500 ms."""
    pdf = write_persona(PERSONAS[0], tmp_path / "cv").pdf
    settings = _settings(tmp_path)
    parse, redaction = measure_parse_and_redaction(settings, pdf)
    _emit(summarise([parse, redaction, measure_ui_page(settings)]), tmp_path)


@pytest.mark.perf
def test_nfr1_match_20k_jobs_cold_and_warm(tmp_path: Path) -> None:
    """NFR-1 (report only): 20,000-job match cold < 3 min and warm < 60 s."""
    pytest.importorskip("bm25s", reason="the matching retriever needs the ml extra")
    pdf = write_persona(PERSONAS[0], tmp_path / "cv").pdf
    cold, warm = measure_match(_settings(tmp_path), pdf, FULL_JOBS)
    _emit(summarise([cold, warm]), tmp_path)
