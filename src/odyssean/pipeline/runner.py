"""The async pipeline runner (NFR-3, FR-33).

`run_pipeline` takes the run lock, fans out over the sources that may run (bounded by a
semaphore), records each source's result, then runs the stages one after another, each in its
own transaction. A source that fails, or a stage that raises, is recorded and never silent; one
failing source does not stop the others. Every connector gets a client bound to the hosts it
declared (T-25). The run lock lease is configurable and the runner heartbeats between steps
(PLAN-001 section 12, item 17).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from sqlalchemy import Engine

from odyssean.config.logging import bind_context
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry, SourceState
from odyssean.domain.employer import Employer
from odyssean.domain.errors import PolicyViolation
from odyssean.domain.raw import RawPosting
from odyssean.llm.accounting import UsageReport
from odyssean.pipeline.reference import refresh_reference
from odyssean.pipeline.report import RunReport, build_report
from odyssean.pipeline.stage import (
    NormaliseStage,
    SourceResult,
    SourceStatus,
    Stage,
    StageContext,
    StageResult,
    fetch_source,
)
from odyssean.storage.runs import (
    DEFAULT_LEASE,
    RunHandle,
    RunStatus,
    record_source_result,
    run_session,
)

logger = logging.getLogger("odyssean.pipeline")

DEFAULT_MAX_CONCURRENT_SOURCES: Final = 4
# Per-source time budget. A paced source (a SmartRecruiters board fetches one page per posting at
# 60 requests a minute) legitimately needs ~15 minutes; this bounds a source that never finishes.
DEFAULT_SOURCE_DEADLINE_SECONDS: Final = 1800.0


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class RunConfig:
    """Everything the runner needs that is not a collaborator."""

    description_max_chars: int
    raw_retention_days: int
    max_concurrent_sources: int = DEFAULT_MAX_CONCURRENT_SOURCES
    max_postings: int | None = None
    source_deadline_seconds: float | None = DEFAULT_SOURCE_DEADLINE_SECONDS  # None: no limit
    lease: timedelta = DEFAULT_LEASE
    reference_dir: Path | None = None  # `<data_dir>/reference`; None skips reference refresh
    now: Callable[[], datetime] = _utc_now


@dataclass
class RunResult:
    """The outcome of a run; the run report (T28) is built from this."""

    run_id: str
    status: RunStatus
    started_at: datetime
    finished_at: datetime
    report: RunReport
    sources: list[SourceResult] = field(default_factory=list)
    stages: list[StageResult] = field(default_factory=list)


def _plan(registry: SourceRegistry, requested: Sequence[str] | None) -> tuple[list[str], list[str]]:
    """Split into sources to run and sources to skip (credentials); refuse unusable requests."""
    ids = list(requested) if requested is not None else registry.source_ids()
    to_run: list[str] = []
    skipped: list[str] = []
    for source_id in ids:
        state = registry.state(source_id)  # raises UnknownSource
        if state is SourceState.ENABLED:
            to_run.append(source_id)
        elif state is SourceState.NEEDS_CREDENTIALS:
            skipped.append(source_id)
        elif requested is not None:
            raise PolicyViolation(
                f"{source_id} is {state.value} and cannot be run", source=source_id
            )
    return to_run, skipped


def _skip_reason(registry: SourceRegistry, source_id: str) -> str:
    return f"missing credentials: {', '.join(registry.missing_credentials(source_id))}"


async def _fan_out(
    registry: SourceRegistry,
    http: HttpClient,
    source_ids: list[str],
    *,
    run_id: str,
    employers: tuple[Employer, ...],
    config: RunConfig,
) -> list[tuple[SourceResult, list[RawPosting]]]:
    gate = asyncio.Semaphore(max(1, config.max_concurrent_sources))

    async def one(source_id: str) -> tuple[SourceResult, list[RawPosting]]:
        connector = registry.get_connector(source_id)
        if connector is None:  # pragma: no cover - enabled sources always have a connector
            raise RuntimeError(f"no connector for {source_id}")
        async with gate:
            with bind_context(run_id=run_id, source=source_id):
                return await fetch_source(
                    connector,
                    http,
                    run_id=run_id,
                    employers=employers,
                    max_postings=config.max_postings,
                    now=config.now,
                    deadline_seconds=config.source_deadline_seconds,
                )

    return list(await asyncio.gather(*(one(s) for s in source_ids)))


def _record_sources(handle: RunHandle, results: list[SourceResult], at: datetime) -> None:
    with handle.transaction() as conn:
        for result in results:
            record_source_result(
                conn,
                result.source_id,
                handle.run_id,
                result.status.value,
                at,
                error_type=result.error_type,
                error_message=result.reason,
                counts={
                    "postings": result.postings,
                    "pages": result.pages,
                    "complete": result.complete,
                    "duration_seconds": round(result.duration_seconds, 3),
                },
            )


def _run_stage(handle: RunHandle, stage: Stage, ctx: StageContext) -> StageResult:
    started = time.monotonic()
    try:
        with handle.transaction() as conn:
            counts = stage.run(conn, ctx)
    except Exception as exc:  # noqa: BLE001 - stage boundary: record the failure, roll back, stop
        logger.error("stage failed", extra={"stage": stage.name, "error_type": type(exc).__name__})
        return StageResult(stage.name, "failed", {}, time.monotonic() - started, type(exc).__name__)
    return StageResult(stage.name, "ok", counts, time.monotonic() - started)


def _overall_status(sources: list[SourceResult], stages: list[StageResult]) -> RunStatus:
    if any(s.status == "failed" for s in stages):
        return RunStatus.FAILED
    attempted = [s for s in sources if s.status is not SourceStatus.SKIPPED]
    if attempted and all(s.status is SourceStatus.FAILED for s in attempted):
        return RunStatus.FAILED
    if any(s.status in (SourceStatus.FAILED, SourceStatus.DEGRADED) for s in attempted):
        return RunStatus.DEGRADED
    return RunStatus.OK


async def run_pipeline(
    engine: Engine,
    registry: SourceRegistry,
    http: HttpClient,
    *,
    run_id: str,
    config: RunConfig,
    sources: Sequence[str] | None = None,
    employers: tuple[Employer, ...] = (),
    stages: Sequence[Stage] | None = None,
    llm_usage: Callable[[], UsageReport] | None = None,
) -> RunResult:
    """Run fetch then stages under the run lock and return what happened (never raises on a
    failing source or stage; raises `PolicyViolation`/`UnknownSource` for a bad request and
    `RunAlreadyActiveError` if another run is active)."""
    to_run, skipped = _plan(registry, sources)
    started = config.now()
    stage_list = list(stages) if stages is not None else [NormaliseStage(config)]
    with run_session(engine, run_id=run_id, now=config.now, lease=config.lease) as handle:
        fetched = await _fan_out(
            registry, http, to_run, run_id=run_id, employers=employers, config=config
        )
        handle.heartbeat()
        refreshed = (
            await refresh_reference(
                handle, registry, http, to_run, reference_dir=config.reference_dir, now=config.now
            )
            if config.reference_dir is not None
            else {}
        )
        results = [refreshed.get(r.source_id, r) for r, _ in fetched] + [
            SourceResult(s, SourceStatus.SKIPPED, reason=_skip_reason(registry, s)) for s in skipped
        ]
        results.sort(key=lambda r: r.source_id)
        _record_sources(handle, results, config.now())
        ctx = StageContext(
            run_id,
            {r.source_id: p for r, p in fetched},
            config.now,
            {r.source_id: r.complete for r, _ in fetched},
        )
        stage_results: list[StageResult] = []
        for stage in stage_list:
            handle.heartbeat()
            outcome = _run_stage(handle, stage, ctx)
            stage_results.append(outcome)
            if outcome.status == "failed":
                break
        status = _overall_status(results, stage_results)
        finished = config.now()
        report = build_report(
            run_id=run_id,
            status=status.value,
            started_at=started,
            finished_at=finished,
            sources=results,
            stages=stage_results,
            registry=registry,
            llm=llm_usage() if llm_usage else None,
        )
        handle.set_outcome(status, report.model_dump(mode="json"))
    return RunResult(run_id, status, started, finished, report, results, stage_results)
