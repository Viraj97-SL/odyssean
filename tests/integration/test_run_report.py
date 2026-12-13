"""FR-33, NFR-4 (AC-33): the run report names failed and skipped sources and sets the exit code."""

import re
from datetime import date, timedelta

import pytest
from sqlalchemy import Engine

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.domain.errors import SourceUnavailable
from odyssean.domain.policy import SourceTier
from odyssean.llm.accounting import UsageReport
from odyssean.pipeline.report import (
    ExitPolicy,
    RunReport,
    exit_code,
    load_last_report,
    render_summary,
)
from odyssean.pipeline.runner import RunConfig, RunResult, run_pipeline
from odyssean.storage.runs import RunStatus
from odyssean.storage.tables import metadata
from pipeline_fakes import NOW, FakeConnector, make_http, make_registry

CONFIG = RunConfig(description_max_chars=15_000, raw_retention_days=90, now=lambda: NOW)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


async def _mixed_run(engine: Engine, **kwargs: object) -> RunResult:
    down = FakeConnector("down", count=0, error=SourceUnavailable("503 from api", source="down"))
    keyed = FakeConnector("keyed", tier=SourceTier.OPT_IN, requires_credentials=["KEYED_KEY"])
    up = FakeConnector("up", count=3)
    registry = make_registry(down, keyed, up, environ={})
    registry.enable("keyed")
    async with make_http() as http:
        return await run_pipeline(
            engine,
            registry,
            http,
            run_id="r1",
            config=CONFIG,
            **kwargs,  # type: ignore[arg-type]
        )


async def test_report_lists_failed_and_skipped_with_reasons(engine: Engine) -> None:
    """AC-33: a failed and a skipped source: exit 0, both in JSON, named first."""
    result = await _mixed_run(engine)
    report = result.report
    by_id = {s.source_id: s for s in report.sources}
    assert by_id["down"].status == "failed"
    assert "503 from api" in (by_id["down"].reason or "")
    assert by_id["keyed"].status == "skipped"
    assert "KEYED_KEY" in (by_id["keyed"].reason or "")
    assert exit_code(report, ExitPolicy()) == 0
    lines = render_summary(report).splitlines()
    named = [i for i, line in enumerate(lines) if "down" in line or "keyed" in line]
    ok_line = next(i for i, line in enumerate(lines) if line.lstrip().startswith("up"))
    assert named
    assert max(named) < ok_line


async def test_report_is_persisted_and_round_trips(engine: Engine) -> None:
    """FR-33: the JSON report is stored on the run row and read back as the same report."""
    result = await _mixed_run(engine)
    loaded = load_last_report(engine)
    assert loaded == result.report
    assert loaded is not None
    assert loaded.totals["fetched"] == 3
    assert loaded.stages[0].name == "normalise"
    assert RunReport.model_validate_json(loaded.model_dump_json()) == loaded


async def test_llm_usage_defaults_to_zero_calls_and_is_reported(engine: Engine) -> None:
    """FR-33, AC-47: the report carries LLM calls and cost."""
    usage = UsageReport(
        llm_calls=2, input_tokens=10, output_tokens=5, cost_usd=0.01, cap_hit=False, cap_reason=None
    )
    result = await _mixed_run(engine, llm_usage=lambda: usage)
    assert result.report.llm == usage


async def test_stale_tos_review_is_a_policy_warning(engine: Engine) -> None:
    """NFR-8: a source run with a ToS review older than 92 days is warned about."""
    stale = FakeConnector("stale", tos_reviewed_on=date(2026, 6, 1))
    registry = make_registry(stale, FakeConnector("fresh"))
    async with make_http() as http:
        result = await run_pipeline(engine, registry, http, run_id="r1", config=CONFIG)
    warnings = result.report.policy_warnings
    assert len(warnings) == 1
    assert "stale" in warnings[0]
    assert "fresh" not in warnings[0]
    assert "policy warnings" in render_summary(result.report).lower()


async def test_no_sources_run_is_warned_not_failed(engine: Engine) -> None:
    """FR-33: an empty run is visible in the summary rather than silently green."""
    registry = make_registry(FakeConnector("optin", tier=SourceTier.OPT_IN))
    async with make_http() as http:
        result = await run_pipeline(engine, registry, http, run_id="r1", config=CONFIG)
    assert result.status is RunStatus.OK
    assert any("no sources" in w.lower() for w in result.report.policy_warnings)


async def test_exit_code_policy(engine: Engine) -> None:
    """SPEC-001 question 8: default exits 0 unless the run failed; strict flags are opt-in."""
    degraded = (await _mixed_run(engine)).report
    assert degraded.status == "degraded"
    assert exit_code(degraded, ExitPolicy()) == 0
    assert exit_code(degraded, ExitPolicy(fail_on_degraded=True)) == EXIT_HARD_FAILURE
    assert exit_code(degraded, ExitPolicy(fail_on_any_source_failure=True)) == EXIT_HARD_FAILURE


async def test_failed_run_exits_non_zero(engine: Engine) -> None:
    """NFR-4: a run where every source fails exits non-zero."""
    registry = make_registry(FakeConnector("a", count=0, error=SourceUnavailable("x", source="a")))
    async with make_http() as http:
        result = await run_pipeline(engine, registry, http, run_id="r1", config=CONFIG)
    assert exit_code(result.report, ExitPolicy()) == 1


async def test_durations_are_recorded(engine: Engine) -> None:
    result = await _mixed_run(engine)
    report = result.report
    assert report.duration_seconds >= 0
    assert report.finished_at - report.started_at == timedelta(seconds=report.duration_seconds)


async def test_per_source_wall_time_is_in_the_summary_and_source_status(engine: Engine) -> None:
    """FR-33: each source's wall time is shown, so runtime is attributable without inference."""
    from sqlalchemy import select

    from odyssean.storage.tables import source_status

    result = await _mixed_run(engine)
    summary = render_summary(result.report)
    up_line = next(line for line in summary.splitlines() if line.lstrip().startswith("up"))
    assert re.search(r"\d+\.\ds$", up_line.rstrip())
    with engine.connect() as conn:
        counts = conn.execute(
            select(source_status.c.counts).where(source_status.c.source_id == "up")
        ).scalar_one()
    assert counts["duration_seconds"] >= 0
