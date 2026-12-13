"""`metrics apply-map` and `metrics apply-answers` (FR-29, FR-30)."""

from __future__ import annotations

from pathlib import Path

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.metrics.apply_answers import ApplyAnswersError, run_apply_answers
from odyssean.metrics.apply_map import ApplyMapError, ApplyMapReport, run_apply_map
from odyssean.metrics.apply_map_gate import baseline_from, load_baseline, regressions

DEFAULT_FORMS = "tests/fixtures/apply"
REPORT_NAME = "apply_map.json"
DEFAULT_ANSWERS = "docs/evals/apply_answers"
ANSWERS_REPORT_NAME = "apply_answers.json"


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(EXIT_HARD_FAILURE)


def _echo_summary(report: ApplyMapReport) -> None:
    typer.echo(f"apply-map: {report.snapshots} snapshots {dict(report.forms)} seed {report.seed}")
    for arm_name, arm in report.arms.items():
        if arm.overall is None:
            typer.echo(f"  {arm_name}: not run ({arm.reason})")
            continue
        for ats, row in {"overall": arm.overall, **arm.per_ats}.items():
            ci = row.accuracy.ci95
            typer.echo(
                f"  {arm_name} {ats}: accuracy {row.accuracy.value} ci95 {ci} "
                f"unmapped {row.unmapped_rate.value} wrong-fill {row.wrong_fill_rate.value} "
                f"required-coverage {row.required_field_coverage.value}"
            )


def apply_map_command(
    forms: str | None, seed: int, out: str | None, baseline: str | None, write_baseline: str | None
) -> None:
    """Replay the mock forms; exit 1 when the committed baseline is not held."""
    try:
        report = run_apply_map(Path(forms or DEFAULT_FORMS), seed=seed)
    except (ApplyMapError, OSError) as error:
        raise _fail(str(error)) from error
    _echo_summary(report)
    if out:
        target = Path(out)
        target.mkdir(parents=True, exist_ok=True)
        (target / REPORT_NAME).write_text(report.model_dump_json(indent=2), encoding="utf-8")
    if write_baseline:
        Path(write_baseline).write_text(
            baseline_from(report).model_dump_json(indent=2), encoding="utf-8"
        )
    if baseline:
        problems = regressions(report, load_baseline(Path(baseline)))
        for problem in problems:
            typer.echo(f"regression: {problem}", err=True)
        if problems:
            raise typer.Exit(EXIT_HARD_FAILURE)


def apply_answers_command(
    set_dir: str | None, seed: int, sanity_floor: float, out: str | None
) -> None:
    """Score answer groundedness; exit 1 when the run is invalid or the gate fails."""
    try:
        report = run_apply_answers(
            Path(set_dir or DEFAULT_ANSWERS), seed=seed, sanity_floor=sanity_floor
        )
    except (ApplyAnswersError, OSError) as error:
        raise _fail(str(error)) from error
    typer.echo(report.summary())
    if out:
        target = Path(out)
        target.mkdir(parents=True, exist_ok=True)
        (target / ANSWERS_REPORT_NAME).write_text(
            report.model_dump_json(indent=2), encoding="utf-8"
        )
    if not report.gate_passed:
        raise typer.Exit(EXIT_HARD_FAILURE)
