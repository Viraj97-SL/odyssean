"""`eval freeze` and `eval verify` (SPEC-005 FR-7). Thin wrappers over `odyssean.evals.freeze`."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_USAGE
from odyssean.config.settings import load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals import freeze as freeze_service
from odyssean.evals.labels import SET_NAMES

MANIFEST_NAME = "manifest.json"
EVALS_ROOT = Path("docs/evals")
_SET = typer.Argument(help="postings, pairs or relevance.")
_ROOT = typer.Option("--evals-root", help="The docs/evals folder the human sets live in.")


def freeze_command(
    set_name: Annotated[str, _SET],
    evals_root: Annotated[Path, _ROOT] = EVALS_ROOT,
    held_out_share: Annotated[
        float, typer.Option(min=0.0, max=0.9)
    ] = freeze_service.HELD_OUT_SHARE,
) -> None:
    """Freeze a fully labelled set into docs/evals/human with its manifest."""
    try:
        manifest = freeze_service.freeze(
            load_settings().data_dir,
            set_name,
            evals_root,
            today=date.today(),
            held_out_share=held_out_share,
        )
    except OdysseanError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_USAGE) from exc
    typer.echo(f"froze {manifest.labels_file}: {manifest.counts}")
    if manifest.intra_rater is not None:
        typer.echo(
            f"intra-rater on {manifest.intra_rater.repeats} repeats: "
            f"kappa {manifest.intra_rater.kappa}, PABAK {manifest.intra_rater.pabak}"
        )


def verify_command(
    set_name: Annotated[str | None, typer.Argument(help="One set (default: all).")] = None,
    evals_root: Annotated[Path, _ROOT] = EVALS_ROOT,
) -> None:
    """Recompute hashes of the frozen sets; report postings whose local text is unavailable."""
    failed = False
    for name in [set_name] if set_name else list(SET_NAMES):
        if set_name is None and not (evals_root / "human" / name / MANIFEST_NAME).exists():
            typer.echo(f"{name}: not frozen yet.")
            continue
        report = freeze_service.verify(load_settings().data_dir, evals_root, name)
        for problem in report.problems:
            typer.echo(f"{name}: {problem}", err=True)
        failed = failed or bool(report.problems)
        if not report.problems:
            typer.echo(f"{name}: hashes match; {len(report.unavailable)} item(s) unavailable.")
    if failed:
        raise typer.Exit(EXIT_HARD_FAILURE)
