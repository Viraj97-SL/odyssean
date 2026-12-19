"""Top-level pipeline commands: ingest, process, run, and `report last` (SPEC-001 8.3)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Final

import typer
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.cli import weekly, wiring
from odyssean.cli.errors import exit_on_domain_errors
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_USAGE
from odyssean.config.settings import Settings, load_settings
from odyssean.connectors.registry import SourceRegistry
from odyssean.domain.employer import Employer
from odyssean.pipeline.reference import REFERENCE_IDS
from odyssean.pipeline.report import ExitPolicy, exit_code, load_last_report, render_summary
from odyssean.pipeline.runner import run_pipeline
from odyssean.pipeline.source_check import checkable_sources
from odyssean.pipeline.stage import NormaliseStage, SourceStatus, Stage, fetch_source
from odyssean.pipeline.stages import ProcessFrom, build_stages, process_offline
from odyssean.storage.employers import list_employers
from odyssean.storage.engine import create_db_engine

PROCESS_SOURCES: Final = ("raw", "clean")
NOT_READY: Final = "the database is not ready; run `odyssean db migrate` first."

SourceOption = Annotated[
    list[str] | None, typer.Option("--source", help="Limit to a source (repeatable).")
]
ResumeOption = Annotated[
    str | None,
    typer.Option(
        "--resume",
        help="Continue a failed or abandoned run by id: finished sources are not fetched again.",
    ),
]
FailOnDegraded = Annotated[
    bool, typer.Option("--fail-on-degraded", help="Exit 1 when the run is degraded.")
]
FailOnSource = Annotated[
    bool, typer.Option("--fail-on-source-failure", help="Exit 1 when any source failed.")
]


def _fail(message: str, code: int = EXIT_HARD_FAILURE) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code)


def _employers(engine: Engine) -> tuple[Employer, ...]:
    try:
        with engine.connect() as conn:
            return tuple(list_employers(conn, active_only=True))
    except (OperationalError, ProgrammingError) as exc:
        raise _fail(NOT_READY) from exc


async def _execute(
    engine: Engine,
    settings: Settings,
    registry: SourceRegistry,
    sources: Sequence[str] | None,
    stages: Sequence[Stage],
    policy: ExitPolicy,
    resume: str | None = None,
) -> tuple[int, str]:
    employers = _employers(engine)
    observability = wiring.make_observability(settings)
    try:
        async with wiring.make_http_client(settings) as http:
            result = await run_pipeline(
                engine,
                registry,
                http,
                run_id=resume or wiring.new_run_id(),
                config=wiring.run_config(settings),
                sources=sources or None,
                employers=employers,
                stages=stages,
                llm_usage=wiring.llm_usage(settings),
                resume=resume is not None,
                observability=observability,
            )
    finally:
        observability.close()
    typer.echo(render_summary(result.report))
    return exit_code(result.report, policy), result.run_id


def _weekly_snapshot(settings: Settings, engine: Engine, run_id: str, *, confirm: bool) -> None:
    """Build the snapshot after a successful run; send dry-run unless `confirm`."""
    from odyssean.cli import snapshot as snapshot_cli  # late: snapshot imports this package

    week = weekly.default_week(wiring.today())
    if weekly.is_first_run_without_data(engine, week):
        typer.echo(
            f"nothing to report yet: no postings were open in {week} and no snapshot has been "
            "built before (first run on a new database). No snapshot built, no email sent."
        )
        return
    minimum = snapshot_cli.resolve_cli_min_cell(None, override=False)
    out = snapshot_cli.build_and_report(
        settings, week=None, out=None, min_cell=minimum, sources=None, confirm=False, run_id=run_id
    )
    if out is None:
        return
    with exit_on_domain_errors():
        result = weekly.send_snapshot(settings, out, confirm=confirm)
    snapshot_cli.report_send(result, engine, run_id)


def _guarded_weekly_snapshot(
    settings: Settings, engine: Engine, run_id: str, *, confirm: bool
) -> None:
    """The weekly snapshot step; a failure pings the healthcheck as failed and alerts (FR-16/17)."""
    try:
        _weekly_snapshot(settings, engine, run_id, confirm=confirm)
    except typer.Exit as exc:
        if exc.exit_code != 0:
            wiring.make_observability(settings).notify_step_failed(run_id, "snapshot", "Exit")
        raise
    except Exception as exc:
        wiring.make_observability(settings).notify_step_failed(
            run_id, "snapshot", type(exc).__name__
        )
        raise


def _run_live(
    sources: Sequence[str] | None,
    policy: ExitPolicy,
    *,
    full: bool,
    weekly_confirm: bool | None = None,
    resume: str | None = None,
) -> None:
    """Run the pipeline; `weekly_confirm` not None also builds the snapshot (and sends if True)."""
    settings = load_settings()
    with exit_on_domain_errors():
        registry = wiring.load_registry(settings)
        stages: list[Stage] = (
            build_stages(settings, registry.uk_focused_ids())
            if full
            else [NormaliseStage(settings)]
        )
        engine = create_db_engine(settings)
        try:
            code, run_id = asyncio.run(
                _execute(engine, settings, registry, sources, stages, policy, resume)
            )
            if code == 0 and weekly_confirm is not None:
                _guarded_weekly_snapshot(settings, engine, run_id, confirm=weekly_confirm)
        finally:
            engine.dispose()
    raise typer.Exit(code)


async def _dry_run(
    engine: Engine, settings: Settings, registry: SourceRegistry, sources: Sequence[str] | None
) -> int:
    employers = _employers(engine)
    ids = (
        [i for s in sources for i in checkable_sources(registry, s)]
        if sources
        else registry.enabled_ids()
    )
    failed = 0
    async with wiring.make_http_client(settings) as http:
        for source_id in ids:
            connector = registry.get_connector(source_id)
            if connector is None or source_id in REFERENCE_IDS:
                continue
            result, _ = await fetch_source(
                connector,
                http,
                run_id="dry-run",
                employers=employers,
                max_postings=None,
                now=lambda: datetime.now(UTC),
            )
            failed += result.status is SourceStatus.FAILED
            typer.echo(f"{source_id:<18} {result.status.value:<9} {result.postings} postings")
    typer.echo("dry run: nothing was stored.")
    return EXIT_HARD_FAILURE if failed else 0


def _run_dry(sources: Sequence[str] | None) -> None:
    settings = load_settings()
    with exit_on_domain_errors():
        registry = wiring.load_registry(settings)
        engine = create_db_engine(settings)
        try:
            code = asyncio.run(_dry_run(engine, settings, registry, sources))
        finally:
            engine.dispose()
    raise typer.Exit(code)


def ingest(
    source: SourceOption = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Fetch but store nothing.")] = False,
    fail_on_degraded: FailOnDegraded = False,
    fail_on_source_failure: FailOnSource = False,
    resume: ResumeOption = None,
) -> None:
    """Fetch postings into the raw layer (PII stripped) and normalise them."""
    if dry_run:
        _run_dry(source)
    else:
        policy = ExitPolicy(fail_on_degraded, fail_on_source_failure)
        _run_live(source, policy, full=False, resume=resume)


def process(
    from_layer: Annotated[str, typer.Option("--from", help="Start from `raw` or `clean`.")] = "raw",
) -> None:
    """Normalise, dedup and enrich from stored data (no network)."""
    if from_layer not in PROCESS_SOURCES:
        raise _fail(f"--from must be one of {', '.join(PROCESS_SOURCES)}", EXIT_USAGE)
    layer: ProcessFrom = "raw" if from_layer == "raw" else "clean"
    settings = load_settings()
    with exit_on_domain_errors():
        registry = wiring.load_registry(settings)
        engine = create_db_engine(settings)
        try:
            outcome = process_offline(engine, settings, layer, registry.uk_focused_ids())
        except (OperationalError, ProgrammingError) as exc:
            raise _fail(NOT_READY) from exc
        finally:
            engine.dispose()
    typer.echo(
        f"processed from {outcome.from_layer}: {outcome.normalised} normalised, "
        f"{outcome.deduped_jobs} jobs deduped ({outcome.merged} merged), "
        f"{outcome.enriched} enriched."
    )


def run(
    weekly_snapshot: Annotated[
        bool, typer.Option("--weekly", help="Also build the snapshot and prepare the email.")
    ] = False,
    confirm: Annotated[
        bool, typer.Option("--confirm", help="With --weekly, actually send the email.")
    ] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Store nothing.")] = False,
    source: SourceOption = None,
    fail_on_degraded: FailOnDegraded = False,
    fail_on_source_failure: FailOnSource = False,
    resume: ResumeOption = None,
) -> None:
    """Ingest and process (and, with --weekly, build the snapshot)."""
    if dry_run:
        _run_dry(source)
    else:
        _run_live(
            source,
            ExitPolicy(fail_on_degraded, fail_on_source_failure),
            full=True,
            weekly_confirm=confirm if weekly_snapshot else None,
            resume=resume,
        )


def report_last(
    as_json: Annotated[bool, typer.Option("--json", help="Print the report as JSON.")] = False,
) -> None:
    """Print the latest run report."""
    engine = create_db_engine(load_settings())
    try:
        report = load_last_report(engine)
    except (OperationalError, ProgrammingError) as exc:
        raise _fail(NOT_READY) from exc
    finally:
        engine.dispose()
    if report is None:
        raise _fail("no run report is stored yet; run `odyssean run` first.")
    typer.echo(report.model_dump_json(indent=2) if as_json else render_summary(report))
