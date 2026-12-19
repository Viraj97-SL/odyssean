"""The async pipeline runner (NFR-3, FR-33).

`run_pipeline` takes the run lock, fans out over the sources that may run (bounded by a
semaphore) writing each source's postings to the database in batches as they arrive, records
each source's result in `run_source`, then runs the stages one after another, each in its own
transaction and each reading the postings back from the database. `resume=True` continues a
failed or abandoned run without fetching finished sources again (SPEC-004, ADR-0009).

A source that fails, or a stage that raises, is recorded and never silent; one failing source
does not stop the others. Every connector gets a client bound to the hosts it declared (T-25).
The run lock lease is configurable and kept alive by a heartbeat (PLAN-001 section 12, item 17).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine, select

from odyssean.config.logging import bind_context
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry, SourceState
from odyssean.domain.employer import Employer
from odyssean.domain.errors import PolicyViolation
from odyssean.llm.accounting import UsageReport
from odyssean.observability.alerts import Problem
from odyssean.observability.observer import Observability, RunObserver
from odyssean.pipeline.reference import refresh_reference
from odyssean.pipeline.report import RunReport, build_report
from odyssean.pipeline.sink import DEFAULT_BATCH_SIZE, PostingSink
from odyssean.pipeline.stage import (
    NormaliseStage,
    SourceResult,
    SourceStatus,
    Stage,
    StageContext,
    StageResult,
    fetch_source,
)
from odyssean.storage.run_sources import (
    FINISHED_STATUSES,
    finish_source,
    load_sources,
    mark_running,
    register_sources,
    reset_sources,
)
from odyssean.storage.runs import (
    DEFAULT_LEASE,
    RunAlreadyActiveError,
    RunHandle,
    RunNotResumableError,
    RunStatus,
    record_source_result,
    run_session,
)
from odyssean.storage.tables import run

DEFAULT_IO_THREADS = 16
logger = logging.getLogger("odyssean.pipeline")

DEFAULT_MAX_CONCURRENT_SOURCES: Final = 4
# Per-source time budget (override per source with `source_deadline_overrides`). A paced source
# (a SmartRecruiters board fetches one page per posting at 60 requests a minute) legitimately needs
# a long time; this bounds a source that never finishes.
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
    fetch_batch_size: int = DEFAULT_BATCH_SIZE  # postings per database write while fetching
    io_threads: int = DEFAULT_IO_THREADS  # cap on the event loop's default thread pool
    source_deadline_seconds: float | None = DEFAULT_SOURCE_DEADLINE_SECONDS  # None: no limit
    # Per-source budgets that replace `source_deadline_seconds` for the named sources; 0 means no
    # limit for that source. Ignored when the global deadline is disabled.
    source_deadline_overrides: Mapping[str, float] = field(default_factory=dict)
    lease: timedelta = DEFAULT_LEASE
    reference_dir: Path | None = None  # `<data_dir>/reference`; None skips reference refresh
    now: Callable[[], datetime] = _utc_now

    def deadline_for(self, source_id: str) -> float | None:
        """The time budget for one source: its override if any, else the global deadline."""
        if self.source_deadline_seconds is None:
            return None
        return self.source_deadline_overrides.get(source_id, self.source_deadline_seconds) or None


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
    handle: RunHandle,
    sink: PostingSink,
    observer: RunObserver,
    employers: tuple[Employer, ...],
    config: RunConfig,
) -> list[SourceResult]:
    """Fetch the sources concurrently; postings go to the database in batches as they arrive."""
    gate = asyncio.Semaphore(max(1, config.max_concurrent_sources))
    run_id = handle.run_id

    async def one(source_id: str) -> SourceResult:
        connector = registry.get_connector(source_id)
        if connector is None:  # pragma: no cover - enabled sources always have a connector
            raise RuntimeError(f"no connector for {source_id}")
        async with gate:
            with bind_context(run_id=run_id, source=source_id), observer.source_span(source_id):
                mark_running(handle.engine, run_id, source_id, config.now())
                observer.source_started(source_id)
                result, _ = await fetch_source(
                    connector,
                    http,
                    run_id=run_id,
                    employers=employers,
                    max_postings=config.max_postings,
                    now=config.now,
                    deadline_seconds=config.deadline_for(source_id),
                    sink=sink,
                    batch_size=config.fetch_batch_size,
                )
                _finish(handle.engine, run_id, result, config.now())
                _report_source(observer, result)
                return result

    return await _supervised(handle, [one(s) for s in source_ids])


LOCK_WATCH_SECONDS = 1.0


async def _supervised(
    handle: RunHandle, coroutines: list[Coroutine[Any, Any, SourceResult]]
) -> list[SourceResult]:
    """Run the sources together: one raising cancels its siblings (none keeps writing after the
    run has failed and released its lock), and a lost lock cancels them all."""
    group = asyncio.ensure_future(_gather_all(coroutines))
    watcher = asyncio.ensure_future(_watch_lock(handle))
    try:
        await asyncio.wait({group, watcher}, return_when=asyncio.FIRST_COMPLETED)
        if not group.done():  # the watcher fired: the lock is gone
            group.cancel()
            await asyncio.gather(group, return_exceptions=True)
            handle.ensure_lock()
        return group.result()
    finally:
        watcher.cancel()
        if not group.done():
            group.cancel()
            await asyncio.gather(group, return_exceptions=True)
        await asyncio.gather(watcher, return_exceptions=True)


async def _gather_all(coroutines: list[Coroutine[Any, Any, SourceResult]]) -> list[SourceResult]:
    try:
        async with asyncio.TaskGroup() as tasks:
            created = [tasks.create_task(c) for c in coroutines]
    except BaseExceptionGroup as group:
        raise group.exceptions[0] from None  # callers handle the first real cause, not the group
    return [t.result() for t in created]


async def _watch_lock(handle: RunHandle) -> None:
    while not handle.lock_lost:
        await asyncio.sleep(LOCK_WATCH_SECONDS)


def _report_source(observer: RunObserver, result: SourceResult) -> None:
    observer.source_finished(
        result.source_id,
        result.status.value,
        postings=result.postings,
        pages=result.pages,
        error_type=result.error_type,
    )


def _finish(engine: Engine, run_id: str, result: SourceResult, at: datetime) -> None:
    finish_source(
        engine,
        run_id,
        result.source_id,
        status=result.status.value,
        at=at,
        pages=result.pages,
        postings=result.postings,
        complete=result.complete,
        error_type=result.error_type,
        error_message=result.reason,
    )


def _plan_sources(
    engine: Engine,
    run_id: str,
    to_run: list[str],
    skipped: list[str],
    *,
    resume: bool,
) -> tuple[list[str], list[str]]:
    """Register the run's sources; on resume keep finished ones and reset the rest.

    Returns the sources to fetch now and the sources to record as skipped now.
    """
    known = {row.source: row for row in load_sources(engine, run_id)} if resume else {}
    done = {s for s, row in known.items() if row.status in FINISHED_STATUSES}
    to_fetch = [s for s in to_run if s not in done]
    new_skipped = [s for s in skipped if s not in done]
    reset_sources(engine, run_id, [s for s in to_fetch if s in known])
    register_sources(engine, run_id, to_fetch + new_skipped)
    unfinished = [s for s, row in known.items() if row.status not in FINISHED_STATUSES]
    for source in sorted(set(unfinished) - set(to_fetch) - set(new_skipped)):
        # interrupted and not retried this time: say so rather than leave it "running"
        _mark_interrupted(engine, run_id, source)
    return to_fetch, new_skipped


def _mark_interrupted(engine: Engine, run_id: str, source: str) -> None:
    finish_source(
        engine,
        run_id,
        source,
        status=SourceStatus.FAILED.value,
        at=_utc_now(),
        pages=0,
        postings=0,
        complete=False,
        error_type="Interrupted",
        error_message="the run ended before this source finished and it was not retried",
    )


def _ledger_results(engine: Engine, run_id: str) -> dict[str, SourceResult]:
    """Every source of the run as a `SourceResult`, read back from `run_source`."""
    out: dict[str, SourceResult] = {}
    for row in load_sources(engine, run_id):
        try:
            status = SourceStatus(row.status)
        except ValueError:  # still pending or running: it never reported an outcome
            status = SourceStatus.FAILED
        out[row.source] = SourceResult(
            source_id=row.source,
            status=status,
            reason=row.error_message,
            error_type=row.error_type,
            postings=row.postings,
            pages=row.pages,
            complete=row.complete,
            duration_seconds=row.duration_seconds,
        )
    return out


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


def _run_stage(
    handle: RunHandle, stage: Stage, ctx: StageContext, observer: RunObserver
) -> StageResult:
    handle.ensure_lock()  # a run that lost its lock must not write stages beside the new holder
    started = time.monotonic()
    observer.stage_started(stage.name)
    with bind_context(stage=stage.name), observer.stage_span(stage.name):
        logger.info("stage started", extra={"stage": stage.name})
        try:
            with handle.transaction() as conn:
                counts = stage.run(conn, ctx)
        except Exception as exc:  # noqa: BLE001 - stage boundary: record the failure, roll back, stop
            logger.error("stage failed", extra={"error_type": type(exc).__name__})
            outcome = StageResult(
                stage.name, "failed", {}, time.monotonic() - started, type(exc).__name__
            )
        else:
            outcome = StageResult(stage.name, "ok", counts, time.monotonic() - started)
            logger.info("stage finished", extra={"seconds": round(outcome.duration_seconds, 1)})
    observer.stage_finished(stage.name, outcome.status, outcome.counts, outcome.error_type)
    return outcome


def _problems(sources: Sequence[SourceResult], stages: Sequence[StageResult]) -> list[Problem]:
    """What an alert should name: failed or degraded sources and failed stages, by error type."""
    found = [
        Problem("source", s.source_id, s.status.value, s.error_type)
        for s in sources
        if s.status in (SourceStatus.FAILED, SourceStatus.DEGRADED)
    ]
    found.extend(
        Problem("stage", s.name, s.status, s.error_type) for s in stages if s.status == "failed"
    )
    return found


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
    resume: bool = False,
    observability: Observability | None = None,
) -> RunResult:
    """Run fetch then stages under the run lock and return what happened (never raises on a
    failing source or stage; raises `PolicyViolation`/`UnknownSource` for a bad request,
    `RunAlreadyActiveError` if another run is active and `RunNotResumableError` for a bad
    `resume`). With `resume`, sources already finished for this run are not fetched again.
    `observability` adds spans, pings and alerts; the run timeline is always recorded."""
    to_run, skipped = _plan(registry, sources)
    # `asyncio.timeout` cannot interrupt a thread, so blocking work (DNS lookups, connectors that
    # call `to_thread`) is bounded by a capped pool here and by each client's own socket timeout;
    # the per-source deadline then stops *waiting* for it. See ADR-0011.
    pool = ThreadPoolExecutor(max_workers=config.io_threads, thread_name_prefix="odyssean-io")
    asyncio.get_running_loop().set_default_executor(pool)
    observer = (observability or Observability()).for_run(engine, run_id, config.now)
    try:
        with bind_context(run_id=run_id), observer.run_span():
            try:
                return await _execute(
                    engine, registry, http, run_id, config, observer,
                    _Request(to_run, skipped, employers, stages, llm_usage, resume),
                )  # fmt: skip
            except (RunAlreadyActiveError, RunNotResumableError):
                raise  # nothing of this run started: no event, ping or alert
            except BaseException as exc:
                observer.run_crashed(type(exc).__name__)
                raise
    finally:
        # Do not leak the pool across runs on one loop; a thread stuck in blocking work is left to
        # end on its own socket timeout rather than holding the process up.
        pool.shutdown(wait=False, cancel_futures=True)


@dataclass(frozen=True)
class _Request:
    """What to run, after `_plan`."""

    to_run: list[str]
    skipped: list[str]
    employers: tuple[Employer, ...]
    stages: Sequence[Stage] | None
    llm_usage: Callable[[], UsageReport] | None
    resume: bool


async def _execute(
    engine: Engine,
    registry: SourceRegistry,
    http: HttpClient,
    run_id: str,
    config: RunConfig,
    observer: RunObserver,
    request: _Request,
) -> RunResult:
    stage_list = list(request.stages) if request.stages is not None else [NormaliseStage(config)]
    with run_session(
        engine, run_id=run_id, now=config.now, lease=config.lease, resume=request.resume
    ) as handle:
        started = _run_started_at(engine, run_id, config.now())
        observer.run_started(resumed=request.resume)
        to_fetch, new_skipped = _plan_sources(
            engine, run_id, request.to_run, request.skipped, resume=request.resume
        )
        results = await _fetch_phase(
            engine,
            registry,
            http,
            handle,
            observer,
            config,
            request.employers,
            to_fetch,
            new_skipped,
        )
        ctx = StageContext(
            run_id,
            config.now,
            {r.source_id: r.complete for r in results if r.status is not SourceStatus.SKIPPED},
        )
        stage_results: list[StageResult] = []
        for stage in stage_list:
            handle.heartbeat()
            outcome = _run_stage(handle, stage, ctx, observer)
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
            llm=request.llm_usage() if request.llm_usage else None,
        )
        handle.set_outcome(status, report.model_dump(mode="json"))
        observer.run_finished(status.value, _problems(results, stage_results))
    return RunResult(run_id, status, started, finished, report, results, stage_results)


async def _fetch_phase(
    engine: Engine,
    registry: SourceRegistry,
    http: HttpClient,
    handle: RunHandle,
    observer: RunObserver,
    config: RunConfig,
    employers: tuple[Employer, ...],
    to_fetch: list[str],
    new_skipped: list[str],
) -> list[SourceResult]:
    """Fetch, refresh reference data, record every source; returns all sources of the run."""
    run_id = handle.run_id
    sink = PostingSink(
        engine, run_id, retention_days=config.raw_retention_days, guard=handle.ensure_lock
    )
    fetched = await _fan_out(
        registry,
        http,
        to_fetch,
        handle=handle,
        sink=sink,
        observer=observer,
        employers=employers,
        config=config,
    )
    handle.heartbeat()
    refreshed = (
        await refresh_reference(
            handle, registry, http, to_fetch, reference_dir=config.reference_dir, now=config.now
        )
        if config.reference_dir is not None
        else {}
    )
    fresh = [refreshed.get(r.source_id, r) for r in fetched]
    skipped_now = [
        SourceResult(s, SourceStatus.SKIPPED, reason=_skip_reason(registry, s)) for s in new_skipped
    ]
    for result in [*refreshed.values(), *skipped_now]:
        _finish(engine, run_id, result, config.now())
        _report_source(observer, result)
    _record_sources(handle, fresh + skipped_now, config.now())
    by_id = _ledger_results(engine, run_id)
    by_id.update({r.source_id: r for r in fresh + skipped_now})
    return [by_id[s] for s in sorted(by_id)]


def _run_started_at(engine: Engine, run_id: str, default: datetime) -> datetime:
    """When the run first started (a resumed run keeps its original start)."""
    with engine.connect() as conn:
        found = conn.execute(select(run.c.started_at).where(run.c.run_id == run_id)).scalar()
    return found if isinstance(found, datetime) else default
