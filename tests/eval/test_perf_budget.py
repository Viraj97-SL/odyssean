"""NFR-1 (EXP-004): performance budget on a synthetic load. Marker `perf` for the slow run.

The default run only exercises the harness at a small size; `pytest -m perf` runs the 100,000
job measurement. The budget is the provisional NFR-1 figure (50,000 postings through normalise,
dedup and enrich in under 10 minutes), scaled linearly.
"""

from __future__ import annotations

import json
from itertools import count
from pathlib import Path

import pytest

from odyssean.metrics.perf import (
    REFERENCE_BUDGET_SECONDS,
    REFERENCE_JOBS,
    SNAPSHOT_JOBS,
    measure_load,
    reprocess_budget_seconds,
    synthetic_rows,
)
from odyssean.metrics.replay import Clock

SMOKE_JOBS = 300


def _ticking_clock() -> Clock:
    ticks = count()
    return lambda: next(ticks) * 0.01


def test_budget_scales_linearly_from_the_nfr1_reference() -> None:
    """NFR-1: 50,000 postings in 10 minutes, so 100,000 get 20 and 5,000 get 1."""
    assert reprocess_budget_seconds(REFERENCE_JOBS) == REFERENCE_BUDGET_SECONDS
    assert reprocess_budget_seconds(SNAPSHOT_JOBS) == 2 * REFERENCE_BUDGET_SECONDS
    assert reprocess_budget_seconds(5_000) == 60.0


def test_synthetic_rows_are_deterministic_and_unique() -> None:
    """NFR-1: the load is a pure function of its size and has no repeated source ids."""
    first = [r["payload"] for r in synthetic_rows(50)]
    assert first == [r["payload"] for r in synthetic_rows(50)]
    assert len({(p["source"], p["source_job_id"]) for p in first}) == 50
    assert first[9]["title"] == first[8]["title"]  # every tenth is a repost of the one before


def test_measure_load_smoke() -> None:
    """NFR-1: the measurement runs end to end, dedups the reposts and reports each stage."""
    report = measure_load(SMOKE_JOBS, clock=_ticking_clock())
    assert report.jobs_loaded == SMOKE_JOBS
    assert report.jobs_clean == SMOKE_JOBS  # dedup marks, it does not delete
    reposts = SMOKE_JOBS // 10
    assert reposts - 1 <= report.merged <= reposts + reposts // 2  # reposts, few false merges
    assert report.reprocess_seconds == pytest.approx(report.stage_seconds.total)
    assert report.within_budget
    assert report.query_p95_ms is not None
    assert "not measured" in report.snapshot_build


@pytest.mark.perf
def test_nfr1_reprocess_100k_synthetic_jobs(tmp_path: Path) -> None:
    """NFR-1: 100,000 synthetic postings are reprocessed within the scaled 10-minute budget."""
    report = measure_load(SNAPSHOT_JOBS)
    (tmp_path / "perf.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    print(json.dumps(json.loads(report.model_dump_json()), indent=2))  # noqa: T201
    assert report.jobs_clean == SNAPSHOT_JOBS
    assert report.within_budget, f"{report.reprocess_seconds:.0f}s > {report.budget_seconds:.0f}s"
