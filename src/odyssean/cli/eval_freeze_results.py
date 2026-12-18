"""`odyssean eval freeze-results EXP-0xx`: write the latest run of each arm to docs/evals."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_USAGE
from odyssean.config.settings import load_settings
from odyssean.evals.freeze_results import FreezeResultsError, freeze_results, results_area

DEFAULT_EVALS_ROOT = Path("docs") / "evals"


def freeze_results_command(
    experiment: Annotated[str, typer.Argument(help="EXP-019, EXP-020 or EXP-021.")],
    evals_root: Annotated[
        Path, typer.Option(help="The docs/evals folder to write results under.")
    ] = DEFAULT_EVALS_ROOT,
) -> None:
    """Freeze the latest stored run of each arm into committed results files."""
    try:
        out_dir = evals_root / results_area(experiment) / "results"
        written = freeze_results(load_settings(), experiment, out_dir)
    except FreezeResultsError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_USAGE) from exc
    for path in written:
        typer.echo(f"froze {path.as_posix()}")
    typer.echo("next: `odyssean eval report` to refresh docs/evals/RESULTS.md")
