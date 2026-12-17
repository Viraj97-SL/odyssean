"""`snapshot` and `config` commands."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.cli import weekly, wiring
from odyssean.cli.errors import exit_on_domain_errors
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, EXIT_USAGE
from odyssean.config.settings import Settings, load_settings, render_config
from odyssean.delivery import SendResult
from odyssean.domain.errors import ConfigurationError
from odyssean.pipeline.report import record_send_result
from odyssean.snapshot.gate import PublicationRefusedError
from odyssean.snapshot.publish import NothingToPublishError
from odyssean.snapshot.render import LinkedInTooLongError
from odyssean.snapshot.rows import parse_week
from odyssean.snapshot.suppression import MinCell, MinCellError, resolve_min_cell
from odyssean.snapshot.validate import ValidationFailedError
from odyssean.storage.engine import create_db_engine, resolve_database_url, sqlalchemy_url

snapshot_app = typer.Typer(help="Build and send the weekly snapshot.", no_args_is_help=True)
config_app = typer.Typer(help="Inspect configuration.", no_args_is_help=True)


def resolve_cli_min_cell(requested: int | None, *, override: bool) -> MinCell:
    """Resolve `--min-cell` against the configured default and the FR-38 floor.

    A value below 1 is a usage error (exit 2); a value below the floor without the override
    is a policy refusal (exit 3).
    """
    value = requested if requested is not None else load_settings().snapshot.min_cell
    try:
        return resolve_min_cell(value, override=override)
    except MinCellError as exc:
        typer.echo(f"error: {exc}", err=True)
        code = EXIT_USAGE if value < 1 else EXIT_POLICY_REFUSAL
        raise typer.Exit(code) from exc


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code)


@contextmanager
def refusals_exit_with_their_code() -> Iterator[None]:
    """Map publication, validation and nothing-to-publish refusals to exit 3."""
    try:
        yield
    except (
        PublicationRefusedError,
        ValidationFailedError,
        NothingToPublishError,
        LinkedInTooLongError,
    ) as exc:
        raise _fail(str(exc), exc.exit_code) from exc


def _require_database(settings: Settings) -> Engine:
    url = sqlalchemy_url(resolve_database_url(settings))
    if url.get_backend_name() == "sqlite" and url.database and not Path(url.database).exists():
        raise _fail("the database is not ready; run `odyssean db init` first.", EXIT_HARD_FAILURE)
    return create_db_engine(settings)


def build_and_report(
    settings: Settings,
    *,
    week: str | None,
    out: str | None,
    min_cell: MinCell,
    sources: list[str] | None,
    confirm: bool,
    run_id: str | None = None,
) -> Path | None:
    """The body of `snapshot build`; also used by `run --weekly`. Returns the output directory."""
    try:
        chosen = week or weekly.default_week(wiring.today())
        parse_week(chosen)
    except ValueError as exc:
        raise _fail(str(exc), EXIT_USAGE) from exc
    target = Path(out) if out else weekly.default_out_dir(settings, chosen)
    if not weekly.is_inside(target, settings.data_dir) and not confirm:
        typer.echo(f"dry-run: would write the snapshot to {target}, outside the data directory.")
        typer.echo("Pass --confirm to write there.")
        return None
    engine = _require_database(settings)
    try:
        with exit_on_domain_errors(), refusals_exit_with_their_code():
            published = weekly.build_snapshot(
                settings,
                engine,
                week=chosen,
                min_cell=min_cell,
                out_dir=target,
                sources=sources,
                run_id=run_id,
            )
    finally:
        engine.dispose()
    typer.echo(f"snapshot {chosen} written to {published.out_dir} ({len(published.files)} files)")
    return published.out_dir


@snapshot_app.command("build")
def snapshot_build(
    week: Annotated[str | None, typer.Option(help="ISO week, for example 2026-W50.")] = None,
    out: Annotated[str | None, typer.Option(help="Output directory.")] = None,
    min_cell: Annotated[
        int | None, typer.Option("--min-cell", help="Small-cell threshold (default 20).")
    ] = None,
    override_min_cell: Annotated[
        bool,
        typer.Option(
            "--override-min-cell", help="Allow --min-cell below 20; recorded in manifest."
        ),
    ] = False,
    sources: Annotated[
        list[str] | None,
        typer.Option(
            "--sources", help="Use only these sources (repeatable); refused if ineligible."
        ),
    ] = None,
    confirm: Annotated[
        bool, typer.Option("--confirm", help="Allow writing outside the data directory.")
    ] = False,
) -> None:
    """Build the email, charts, LinkedIn text and manifest."""
    resolved = resolve_cli_min_cell(min_cell, override=override_min_cell)
    note = " (override recorded)" if resolved.override_used else ""
    typer.echo(f"min_cell={resolved.value}{note}")
    build_and_report(
        load_settings(), week=week, out=out, min_cell=resolved, sources=sources, confirm=confirm
    )


def report_send(result: SendResult | None, engine: Engine | None, run_id: str | None) -> None:
    """Print the outcome and store it in the run report; a failed send exits 1."""
    if result is None:
        typer.echo("dry-run: no recipients configured (ODYSSEAN_EMAIL_RECIPIENTS); nothing sent.")
        return
    count = result.recipient_count
    typer.echo(f"email {result.status} via {result.transport} to {count} recipient(s):")
    typer.echo("  " + ", ".join(result.recipients_masked))
    if engine is not None:
        record_send_result(engine, result, run_id)
    if result.status == "failed":
        raise _fail(f"sending failed ({result.error})", EXIT_HARD_FAILURE)
    if result.status == "dry_run":
        typer.echo("dry-run: nothing sent. Pass --confirm to send the snapshot email.")


@snapshot_app.command("send")
def snapshot_send(
    week: Annotated[
        str | None, typer.Option(help="ISO week to send (default: latest built).")
    ] = None,
    confirm: Annotated[bool, typer.Option("--confirm", help="Actually send the email.")] = False,
) -> None:
    """Send the snapshot email. Dry-run unless --confirm is given."""
    settings = load_settings()
    try:
        directory = weekly.locate(settings, week)
    except ConfigurationError as exc:
        if confirm:
            raise _fail(str(exc), EXIT_HARD_FAILURE) from exc
        typer.echo("dry-run: no built snapshot found, so nothing would be sent.")
        typer.echo("Run `odyssean snapshot build`, then pass --confirm to send.")
        return
    with exit_on_domain_errors():
        result = weekly.send_snapshot(settings, directory, confirm=confirm)
    engine = create_db_engine(settings)
    try:
        report_send(result, engine, None)
    except (OperationalError, ProgrammingError) as exc:
        raise _fail("the database is not ready; run `odyssean db migrate` first.", 1) from exc
    finally:
        engine.dispose()


@config_app.command("show")
def config_show() -> None:
    """Print the effective configuration with secrets redacted."""
    typer.echo(render_config(load_settings()))
