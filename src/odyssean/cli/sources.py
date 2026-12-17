"""`odyssean sources list | enable | disable | check` (FR-5, SPEC-001 8.3)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.cli import wiring
from odyssean.cli.errors import exit_on_domain_errors
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.cli.source_state import load_choices, save_choices
from odyssean.config.settings import Settings, load_settings
from odyssean.connectors.registry import RegistryEntry, SourceRegistry, SourceState
from odyssean.domain.employer import Employer
from odyssean.domain.policy import tos_review_age_days, tos_review_is_stale
from odyssean.pipeline.reference import REFERENCE_IDS
from odyssean.pipeline.source_check import CHECK_SAMPLE_POSTINGS, checkable_sources
from odyssean.pipeline.stage import SourceResult, SourceStatus, fetch_source
from odyssean.storage.employers import list_employers
from odyssean.storage.engine import create_db_engine, resolve_database_url, sqlalchemy_url

SourceId = Annotated[str, typer.Argument(help="Source id, for example `adzuna`.")]
sources_app = typer.Typer(help="List, enable, disable and check sources.", no_args_is_help=True)


def _list_line(entry: RegistryEntry, today: date) -> str:
    policy = entry.policy
    age = tos_review_age_days(policy, today=today)
    review = f"{age}d{' STALE' if tos_review_is_stale(policy, today=today) else ''}"
    rate = f"{policy.rate_limit.requests_per_minute}/min"
    return (
        f"{policy.source_id:<18} {policy.tier.value:<10} {entry.state.value:<18} "
        f"{review:<11} {rate:<8} {policy.publication.value}"
    )


@sources_app.command("list")
def sources_list() -> None:
    """Show tier, enabled state, ToS review age, rate limit and publication policy."""
    with exit_on_domain_errors():
        registry = wiring.load_registry(load_settings())
    header = f"{'source':<18} {'tier':<10} {'state':<18} {'ToS review':<11} {'rate':<8} publication"
    typer.echo(header)
    entries = registry.entries()
    for entry in entries:
        typer.echo(_list_line(entry, date.today()))
    for entry in entries:
        if entry.state is SourceState.BLOCKED:
            typer.echo(f"{entry.policy.source_id} is blocked: {entry.policy.notes}")
        elif entry.state is SourceState.NEEDS_CREDENTIALS:
            missing = ", ".join(registry.missing_credentials(entry.policy.source_id))
            typer.echo(f"{entry.policy.source_id} needs: {missing}")


@sources_app.command("enable")
def sources_enable(source_id: SourceId) -> None:
    """Enable an opt-in source (refuses `avoid`-tier sources)."""
    settings = load_settings()
    with exit_on_domain_errors():
        registry = wiring.load_registry(settings)
        registry.enable(source_id)  # raises for `avoid` (exit 3) and unknown ids (exit 2)
        save_choices(settings.data_dir, load_choices(settings.data_dir).with_enabled(source_id))
    typer.echo(f"{source_id} enabled.")
    missing = registry.missing_credentials(source_id)
    if missing:
        typer.echo(f"warning: it will be skipped until these are set: {', '.join(missing)}")


@sources_app.command("disable")
def sources_disable(source_id: SourceId) -> None:
    """Disable a source."""
    settings = load_settings()
    with exit_on_domain_errors():
        registry = wiring.load_registry(settings)
        registry.disable(source_id)  # raises for unknown ids (exit 2)
        save_choices(settings.data_dir, load_choices(settings.data_dir).with_disabled(source_id))
    typer.echo(f"{source_id} disabled.")


def _employers(settings: Settings) -> tuple[Employer, ...]:
    """Active employers when the database exists; none when it has not been created yet."""
    url = sqlalchemy_url(resolve_database_url(settings))
    if url.get_backend_name() == "sqlite" and url.database and not Path(url.database).exists():
        return ()  # connecting would create an empty file: `check` stores nothing
    engine = create_db_engine(settings)
    try:
        with engine.connect() as conn:
            return tuple(list_employers(conn, active_only=True))
    except (OperationalError, ProgrammingError):
        return ()
    finally:
        engine.dispose()


async def _sample(
    settings: Settings, registry: SourceRegistry, ids: list[str]
) -> list[SourceResult]:
    employers = _employers(settings)
    results: list[SourceResult] = []
    async with wiring.make_http_client(settings) as http:
        for source_id in ids:
            connector = registry.get_connector(source_id)
            if connector is None or source_id in REFERENCE_IDS:
                continue
            result, _ = await fetch_source(
                connector,
                http,
                run_id="check",
                employers=employers,
                max_postings=CHECK_SAMPLE_POSTINGS,
                now=lambda: datetime.now(UTC),
            )
            results.append(result)
    return results


def _check_line(result: SourceResult) -> str:
    detail = f" - {result.reason}" if result.reason else ""
    return f"{result.source_id:<18} {result.status.value:<9} {result.postings} sampled{detail}"


@sources_app.command("check")
def sources_check(
    source_id: Annotated[str | None, typer.Argument(help="Source id; all if omitted.")] = None,
) -> None:
    """Fetch a tiny sample and report health (nothing is stored)."""
    settings = load_settings()
    with exit_on_domain_errors():
        registry = wiring.load_registry(settings)
        ids = checkable_sources(registry, source_id)
        results = asyncio.run(_sample(settings, registry, ids))
    for result in results:
        typer.echo(_check_line(result))
    for skipped in (s for s in ids if s in REFERENCE_IDS):
        typer.echo(f"{skipped:<18} reference source: refreshed during a run, not sampled")
    if any(r.status is SourceStatus.FAILED for r in results):
        raise typer.Exit(EXIT_HARD_FAILURE)
