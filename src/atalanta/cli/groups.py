"""Command groups of SPEC-001 8.3. Bodies are stubs until the task named in each call."""

from __future__ import annotations

from typing import Annotated

import typer

from atalanta.cli.exit_codes import EXIT_HARD_FAILURE
from atalanta.cli.stub import not_implemented
from atalanta.config.settings import load_settings
from atalanta.reference.loader import ReferenceDataError, load_manifest, verify_integrity
from atalanta.storage.engine import create_db_engine
from atalanta.storage.migrate import upgrade_to_head

SNAPSHOT_DIRNAME = "snapshots"

SourceId = Annotated[str, typer.Argument(help="Source id, for example `adzuna`.")]

db_app = typer.Typer(help="Create or upgrade the database schema.", no_args_is_help=True)
sources_app = typer.Typer(help="List, enable, disable and check sources.", no_args_is_help=True)
employers_app = typer.Typer(help="Manage the employer registry.", no_args_is_help=True)
dedup_app = typer.Typer(help="Inspect duplicate merges.", no_args_is_help=True)
metrics_app = typer.Typer(help="Baseline metrics harness.", no_args_is_help=True)
report_app = typer.Typer(help="Run reports.", no_args_is_help=True)
reference_app = typer.Typer(help="Reference data status.", no_args_is_help=True)


def _migrate() -> None:
    """Shared body of `db init` and `db migrate`: both are idempotent upgrades to head."""
    settings = load_settings()
    engine = create_db_engine(settings)
    try:
        result = upgrade_to_head(engine, snapshot_dir=settings.data_dir / SNAPSHOT_DIRNAME)
    except RuntimeError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    finally:
        engine.dispose()
    if result.previous == result.current:
        typer.echo(f"database is up to date (revision {result.current}).")
        return
    if result.snapshot is not None:
        typer.echo(f"snapshot saved to {result.snapshot}")
    typer.echo(f"database migrated from {result.previous or 'empty'} to {result.current}.")


@db_app.command("init")
def db_init() -> None:
    """Create the schema in an empty database (a no-op once it exists)."""
    _migrate()


@db_app.command("migrate")
def db_migrate() -> None:
    """Upgrade the schema to the latest migration (idempotent; snapshots SQLite first)."""
    _migrate()


@sources_app.command("list")
def sources_list() -> None:
    """Show tier, enabled state, ToS review age, rate limit and publication policy."""
    not_implemented("sources list", "T12")


@sources_app.command("enable")
def sources_enable(source_id: SourceId) -> None:
    """Enable an opt-in source (refuses `avoid`-tier sources)."""
    not_implemented("sources enable", "T12")


@sources_app.command("disable")
def sources_disable(source_id: SourceId) -> None:
    """Disable a source."""
    not_implemented("sources disable", "T12")


@sources_app.command("check")
def sources_check(
    source_id: Annotated[str | None, typer.Argument(help="Source id; all if omitted.")] = None,
) -> None:
    """Fetch a tiny sample and report health (nothing is stored)."""
    not_implemented("sources check", "T57")


@employers_app.command("add")
def employers_add() -> None:
    """Add one employer."""
    not_implemented("employers add", "T20")


@employers_app.command("import")
def employers_import(
    csv_path: Annotated[str, typer.Argument(help="CSV file of employers.")],
) -> None:
    """Import employers from a CSV file."""
    not_implemented("employers import", "T20")


@employers_app.command("list")
def employers_list() -> None:
    """List employers."""
    not_implemented("employers list", "T20")


@dedup_app.command("explain")
def dedup_explain(job_id: Annotated[str, typer.Argument(help="Job id.")]) -> None:
    """Show the evidence behind a merge."""
    not_implemented("dedup explain", "T47")


@metrics_app.command("baseline")
def metrics_baseline(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    seed: Annotated[int, typer.Option(help="Random seed.")] = 0,
) -> None:
    """Run the baseline harness (FR-34)."""
    not_implemented("metrics baseline", "T75")


@report_app.command("last")
def report_last() -> None:
    """Print the latest run report."""
    not_implemented("report last", "T28")


@reference_app.command("status")
def reference_status() -> None:
    """Show ESCO, O*NET and ONS versions and attribution."""
    try:
        verify_integrity()
        datasets = load_manifest().datasets
    except ReferenceDataError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    for dataset in datasets:
        typer.echo(f"{dataset.title}: version {dataset.version}, {dataset.licence}")
        typer.echo(f"  source: {dataset.source_url} (retrieved {dataset.retrieved_on})")
        typer.echo(f"  {dataset.attribution}")
        typer.echo(f"  {dataset.modification_notice}")
    typer.echo("ONS vacancy series: not fetched yet (planned in T42).")
