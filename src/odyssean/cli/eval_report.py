"""`odyssean eval report`: generate docs/evals/RESULTS.md from frozen results (SPEC-005 FR-59)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.evals.prereg import PreregistrationError
from odyssean.evals.results_page import render_results_page

DEFAULT_EVALS_ROOT = Path("docs") / "evals"
DEFAULT_EXPERIMENTS = Path("docs") / "experiments"
DEFAULT_OUTPUT = DEFAULT_EVALS_ROOT / "RESULTS.md"


def report_command(
    evals_root: Annotated[Path, typer.Option(help="Folder holding frozen results.")] = (
        DEFAULT_EVALS_ROOT
    ),
    experiments: Annotated[Path, typer.Option(help="Folder of EXP documents.")] = (
        DEFAULT_EXPERIMENTS
    ),
    output: Annotated[Path, typer.Option(help="Page to write.")] = DEFAULT_OUTPUT,
    check: Annotated[
        bool, typer.Option(help="Write nothing; exit 1 if the page is stale.")
    ] = False,
) -> None:
    """Render every pre-registered EXP with its frozen results, or 'not run yet' and why."""
    try:
        page = render_results_page(evals_root, experiments)
    except (OSError, PreregistrationError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    if check:
        current = (
            output.read_text(encoding="utf-8").replace("\r\n", "\n") if output.is_file() else ""
        )
        if current != page:
            typer.echo(f"{output} is stale; run `odyssean eval report`.", err=True)
            raise typer.Exit(EXIT_HARD_FAILURE)
        typer.echo(f"{output} is up to date.")
        return
    output.write_text(page, encoding="utf-8", newline="\n")
    typer.echo(f"wrote {output}")
