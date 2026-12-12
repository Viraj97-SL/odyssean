"""`odyssean apply doctor` (A65): report the pinned browser and warn when it is stale."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from odyssean.apply.doctor import render, run_doctor
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE

apply_app = typer.Typer(help="Assisted apply (opt-in, M6).", no_args_is_help=True)


@apply_app.command("doctor")
def doctor(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Show the pinned Playwright and Chromium versions. Never installs or updates anything."""
    report = run_doctor()
    typer.echo(json.dumps(report.as_dict(), indent=2) if as_json else render(report))
    if report.has_errors:
        raise typer.Exit(EXIT_HARD_FAILURE)
