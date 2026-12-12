"""Placeholder behaviour for commands whose implementation lands in a later task."""

from __future__ import annotations

from typing import NoReturn

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE


def not_implemented(command: str, task: str) -> NoReturn:
    """Fail loudly (exit 1): a skeleton command must never look like it succeeded."""
    typer.echo(f"error: `{command}` is not implemented yet (planned in {task}).", err=True)
    raise typer.Exit(EXIT_HARD_FAILURE)
