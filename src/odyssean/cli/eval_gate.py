"""`odyssean eval gate`: the offline regression gate over frozen AI metrics (SPEC-005 FR-54)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.evals.experiments.gate import (
    DEFAULT_BASELINES,
    DEFAULT_GATES,
    DEFAULT_LOCK,
    GateConfigError,
    run_gate,
)


def gate_command(
    baselines: Annotated[Path, typer.Option(help="Frozen baselines file.")] = DEFAULT_BASELINES,
    gates: Annotated[Path, typer.Option(help="Tolerances file.")] = DEFAULT_GATES,
    lock: Annotated[Path | None, typer.Option(help="Hash lock of the tolerances.")] = DEFAULT_LOCK,
) -> None:
    """Replay frozen metrics from recordings (no network, no spend); fail on a regression."""
    try:
        report = run_gate(baselines, gates, lock_path=lock)
    except GateConfigError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    if not report.frozen:
        typer.echo("no frozen baselines yet: nothing to gate (no baseline is invented).")
        return
    for finding in report.findings:
        typer.echo(f"FAIL {finding.kind} {finding.subject}: {finding.message}", err=True)
    if report.findings:
        raise typer.Exit(EXIT_HARD_FAILURE)
    typer.echo(f"eval gate passed: {report.checked} frozen metric(s) within tolerance.")
