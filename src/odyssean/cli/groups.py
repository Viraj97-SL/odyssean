"""Command groups of SPEC-001 8.3. Bodies are stubs until the task named in each call."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import Connection
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_USAGE
from odyssean.cli.metrics import baseline_command, fairness_command, match_command, stage_command
from odyssean.cli.metrics_apply import apply_answers_command, apply_map_command
from odyssean.config.settings import load_settings
from odyssean.dedup.audit import explain, render_explanation
from odyssean.domain.employer import ATS_VENDORS, Employer, make_employer_id
from odyssean.reference.loader import ReferenceDataError, load_manifest, verify_integrity
from odyssean.reference.ons import load_cached_series
from odyssean.seed import seed_path
from odyssean.storage.employers import (
    EmployerImportError,
    add_employer,
    import_csv,
    list_employers,
)
from odyssean.storage.engine import create_db_engine
from odyssean.storage.migrate import upgrade_to_head

SNAPSHOT_DIRNAME = "snapshots"
REFERENCE_DIRNAME = "reference"

db_app = typer.Typer(help="Create or upgrade the database schema.", no_args_is_help=True)
employers_app = typer.Typer(help="Manage the employer registry.", no_args_is_help=True)
dedup_app = typer.Typer(help="Inspect duplicate merges.", no_args_is_help=True)
metrics_app = typer.Typer(help="Evaluation harnesses and baseline metrics.", no_args_is_help=True)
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


@contextmanager
def _employer_connection() -> Iterator[Connection]:
    """A transaction on the configured database; a missing schema is a clear exit 1."""
    engine = create_db_engine(load_settings())
    try:
        with engine.begin() as conn:
            yield conn
    except (OperationalError, ProgrammingError) as exc:
        typer.echo("error: the database is not ready; run `odyssean db migrate` first.", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    finally:
        engine.dispose()


@employers_app.command("add")
def employers_add(
    name: Annotated[str, typer.Argument(help="Company name.")],
    vendor: Annotated[
        str | None, typer.Option("--vendor", help=f"ATS vendor: {', '.join(sorted(ATS_VENDORS))}.")
    ] = None,
    slug: Annotated[str | None, typer.Option("--slug", help="Public board slug.")] = None,
    companies_house_number: Annotated[
        str | None, typer.Option("--companies-house-number", help="Eight characters.")
    ] = None,
    inactive: Annotated[
        bool, typer.Option("--inactive", help="Register but do not fetch.")
    ] = False,
) -> None:
    """Add one employer (a no-op if it is already registered)."""
    try:
        employer = Employer(
            employer_id=make_employer_id(name, vendor, slug),
            name=name,
            ats_vendor=vendor,
            board_slug=slug,
            companies_house_number=companies_house_number,
            active=not inactive,
        )
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_USAGE) from exc
    with _employer_connection() as conn:
        added = add_employer(conn, employer)
    typer.echo(f"added {employer.name}." if added else f"{employer.name} is already registered.")


def _import_and_report(csv_path: Path) -> None:
    try:
        with _employer_connection() as conn:
            report = import_csv(conn, csv_path)
    except EmployerImportError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    typer.echo(
        f"{len(report.added)} added, {len(report.duplicates)} duplicate, "
        f"{len(report.invalid)} invalid."
    )
    for problem in [*report.duplicates, *report.invalid]:
        typer.echo(f"  row {problem.row} ({problem.name or 'no name'}): {problem.reason}")


@employers_app.command("import")
def employers_import(
    csv_path: Annotated[Path, typer.Argument(help="CSV file of employers.")],
) -> None:
    """Import employers from a CSV file (name, ats_vendor, board_slug, ...)."""
    _import_and_report(csv_path)


@employers_app.command("seed")
def employers_seed() -> None:
    """Import the bundled starter list of public ATS boards (safe to run again)."""
    _import_and_report(seed_path())


@employers_app.command("list")
def employers_list(
    active_only: Annotated[bool, typer.Option("--active-only", help="Hide inactive.")] = False,
) -> None:
    """List employers."""
    with _employer_connection() as conn:
        employers = list_employers(conn, active_only=active_only)
    for e in employers:
        board = f"{e.ats_vendor}/{e.board_slug}" if e.ats_vendor else "no board"
        typer.echo(f"{e.name}\t{board}\t{'active' if e.active else 'inactive'}")
    typer.echo(f"{len(employers)} employer(s).")


@dedup_app.command("explain")
def dedup_explain(job_id: Annotated[str, typer.Argument(help="Job id.")]) -> None:
    """Show the evidence behind a merge: rule, similarity and the cluster's member ids."""
    with _employer_connection() as conn:
        result = explain(conn, job_id)
    if result is None:
        typer.echo(f"error: job {job_id} not found.", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    typer.echo(render_explanation(result))


@metrics_app.command("baseline")
def metrics_baseline(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    seed: Annotated[int, typer.Option(help="Random seed.")] = 0,
    out: Annotated[str | None, typer.Option(help="Output directory for the reports.")] = None,
    sanity_answers: Annotated[
        str | None,
        typer.Option(
            help="JSON of labeller answers on the sanity subset ({task: {labeller: ...}})."
        ),
    ] = None,
) -> None:
    """Run the baseline harness and write baseline.json and baseline.md (FR-34)."""
    baseline_command(golden, seed, out, sanity_answers)


@metrics_app.command("apply-map")
def metrics_apply_map(
    forms: Annotated[
        str | None, typer.Option(help="Mock ATS form packs (default tests/fixtures/apply).")
    ] = None,
    seed: Annotated[int, typer.Option(help="Random seed for the bootstrap intervals.")] = 0,
    out: Annotated[str | None, typer.Option(help="Directory for apply_map.json.")] = None,
    baseline: Annotated[
        str | None, typer.Option(help="Committed baseline; exit 1 if accuracy regresses.")
    ] = None,
    write_baseline: Annotated[
        str | None, typer.Option(help="Write a baseline from this run to this file.")
    ] = None,
) -> None:
    """Replay the mock ATS forms against the field mapper (FR-29)."""
    apply_map_command(forms, seed, out, baseline, write_baseline)


@metrics_app.command("apply-answers")
def metrics_apply_answers(
    set_dir: Annotated[
        str | None, typer.Option("--set", help="Eval set (default docs/evals/apply_answers).")
    ] = None,
    seed: Annotated[int, typer.Option(help="Random seed for the bootstrap intervals.")] = 0,
    sanity_floor: Annotated[
        float, typer.Option(help="Minimum verifier accuracy on the sanity subset.")
    ] = 0.9,
    out: Annotated[str | None, typer.Option(help="Directory for apply_answers.json.")] = None,
) -> None:
    """Score free-text answer groundedness; fails on any fabricated gating answer (FR-30)."""
    apply_answers_command(set_dir, seed, sanity_floor, out)


def _echo_ons_status() -> None:
    series = load_cached_series(load_settings().data_dir / REFERENCE_DIRNAME)
    if series is None:
        typer.echo("ONS vacancy series: not fetched yet (it is fetched when a run needs it).")
        return
    typer.echo(f"ONS {series.series_id} ({series.title}): release {series.release_date:%d %B %Y}")
    typer.echo(f"  source: {series.source_url} (fetched {series.fetched_at:%Y-%m-%d})")
    typer.echo(f"  {series.attribution}")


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
    _echo_ons_status()


@metrics_app.command("match")
def metrics_match(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    seed: Annotated[int, typer.Option(help="Random seed.")] = 0,
    resamples: Annotated[int, typer.Option(min=10, help="Bootstrap resamples.")] = 500,
    baseline: Annotated[
        str | None,
        typer.Option(help="Committed baseline JSON (default: <golden>/match/baseline.json)."),
    ] = None,
    update_baseline: Annotated[
        bool, typer.Option("--update-baseline", help="Write the current nDCG@10 as the baseline.")
    ] = False,
) -> None:
    """Rank the synthetic posting pools and report nDCG@10, P@10, Recall@50 and MAP (FR-33)."""
    match_command(golden, seed, resamples, baseline, update_baseline)


_BASELINE_HELP = "Committed baseline JSON (default: <golden>/<set>/baseline.json)."
_UPDATE_HELP = "Write the current numbers as the baseline instead of gating."


@metrics_app.command("cv-parse")
def metrics_cv_parse(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    baseline: Annotated[str | None, typer.Option(help=_BASELINE_HELP)] = None,
    update_baseline: Annotated[bool, typer.Option("--update-baseline", help=_UPDATE_HELP)] = False,
) -> None:
    """Parser accuracy per CV template on the synthetic CVs (FR-34)."""
    stage_command("cv-parse", golden, baseline, update_baseline)


@metrics_app.command("pii")
def metrics_pii(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    baseline: Annotated[str | None, typer.Option(help=_BASELINE_HELP)] = None,
    update_baseline: Annotated[bool, typer.Option("--update-baseline", help=_UPDATE_HELP)] = False,
) -> None:
    """PII recall, precision and F2 against known spans (FR-34)."""
    stage_command("pii", golden, baseline, update_baseline)


@metrics_app.command("fairness")
def metrics_fairness(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
) -> None:
    """Name-swap probes (gate) and pronoun, year and gap swaps (warn only) (FR-27)."""
    fairness_command(golden)
