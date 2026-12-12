"""`snapshot` and `config` commands."""

from __future__ import annotations

from typing import Annotated

import typer

from atalanta.cli.exit_codes import EXIT_POLICY_REFUSAL, EXIT_USAGE
from atalanta.cli.stub import not_implemented
from atalanta.config.settings import load_settings, render_config
from atalanta.snapshot.suppression import MinCell, MinCellError, resolve_min_cell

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
) -> None:
    """Build the email, charts, LinkedIn text and manifest."""
    resolved = resolve_cli_min_cell(min_cell, override=override_min_cell)
    note = " (override recorded)" if resolved.override_used else ""
    typer.echo(f"min_cell={resolved.value}{note}")
    not_implemented("snapshot build", "T68")


@snapshot_app.command("send")
def snapshot_send(
    confirm: Annotated[bool, typer.Option("--confirm", help="Actually send the email.")] = False,
) -> None:
    """Send the snapshot email. Dry-run unless --confirm is given."""
    if not confirm:
        typer.echo("dry-run: nothing sent. Pass --confirm to send the snapshot email.")
        return
    not_implemented("snapshot send --confirm", "T67")


@config_app.command("show")
def config_show() -> None:
    """Print the effective configuration with secrets redacted."""
    typer.echo(render_config(load_settings()))
