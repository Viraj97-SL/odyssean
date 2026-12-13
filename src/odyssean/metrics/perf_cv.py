"""CV and matching performance measurements (NFR-1, C88). Report-only.

Each function times one thing against its provisional NFR-1 budget and returns a `Timing`; none
raises when a budget is missed, so a slow machine produces a report, not a failure. The figures
are replaced by EXP-009 and EXP-010 once those measure real models. All input is synthetic.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from odyssean.config.settings import Settings, UISettings
from odyssean.metrics.perf import PERF_RUN_ID, _timed_stages, load_raw
from odyssean.privacy.redaction import Redactor
from odyssean.services.cv import add_cv_file, load_cv_text
from odyssean.services.match import run_matching
from odyssean.storage.engine import create_db_engine
from odyssean.ui.app import create_app

Clock = Callable[[], float]
BUDGETS: Final[dict[str, float]] = {
    "cv_parse": 30.0,  # 2-page CV including the extractor
    "redaction": 10.0,
    "match_cold": 180.0,  # 20,000 jobs, nothing cached
    "match_warm": 60.0,  # same run again
    "ui_page": 0.5,
}
UI_BASE_URL: Final = "http://127.0.0.1:8765"
__all__ = ["BUDGETS", "PERF_RUN_ID", "CvPerfReport", "Timing"]


class Timing(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    seconds: float
    budget_seconds: float
    within_budget: bool
    note: str = ""


class CvPerfReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    timings: list[Timing]
    over_budget: list[str]


def timed(
    name: str,
    budget: float,
    action: Callable[[], object],
    *,
    clock: Clock | None = None,
    note: str = "",
) -> Timing:
    """Run `action` once and record how long it took against `budget` seconds."""
    tick = clock or time.perf_counter
    start = tick()
    action()
    seconds = tick() - start
    return Timing(
        name=name,
        seconds=seconds,
        budget_seconds=budget,
        within_budget=seconds <= budget,
        note=note,
    )


def summarise(timings: Sequence[Timing]) -> CvPerfReport:
    over = [
        f"{t.name}: {t.seconds:.2f}s > {t.budget_seconds:.2f}s"
        for t in timings
        if not t.within_budget
    ]
    return CvPerfReport(timings=list(timings), over_budget=over)


def measure_parse_and_redaction(settings: Settings, pdf: Path) -> tuple[Timing, Timing]:
    """Add and parse the CV (sandboxed extraction included), then redact its text."""
    parse = timed(
        "cv_parse",
        BUDGETS["cv_parse"],
        lambda: add_cv_file(settings, pdf),
        note="extractor as installed; Docling is not part of the default install",
    )
    _, text = load_cv_text(settings)
    redaction = timed(
        "redaction",
        BUDGETS["redaction"],
        lambda: Redactor().redact(text),
        note="deterministic detectors only",
    )
    return parse, redaction


def measure_ui_page(settings: Settings) -> Timing:
    """One request for the landing page on the local app."""
    app = create_app(UISettings(), app_settings=settings)
    with TestClient(app, base_url=UI_BASE_URL) as client:
        return timed("ui_page", BUDGETS["ui_page"], lambda: client.get("/"))


def _prepare_jobs(settings: Settings, jobs: int) -> None:
    engine = create_db_engine(settings)
    try:
        load_raw(engine, jobs)
        with engine.begin() as conn:
            _timed_stages(conn, settings, time.perf_counter)
    finally:
        engine.dispose()


def measure_match(settings: Settings, pdf: Path, jobs: int) -> tuple[Timing, Timing]:
    """Match one CV against `jobs` synthetic postings twice: cold, then warm."""
    _prepare_jobs(settings, jobs)
    add_cv_file(settings, pdf)
    cold = timed(
        "match_cold", BUDGETS["match_cold"], lambda: run_matching(settings), note=f"{jobs} jobs"
    )
    warm = timed(
        "match_warm", BUDGETS["match_warm"], lambda: run_matching(settings), note=f"{jobs} jobs"
    )
    return cold, warm
