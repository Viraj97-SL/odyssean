"""`metrics` commands: `baseline` writes `baseline.json` and `baseline.md` (FR-34); `match`,
`cv-parse`, `pii` and `fairness` print their report and gate (FR-27, FR-33, FR-34)."""

from __future__ import annotations

import shlex
from pathlib import Path

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_USAGE
from odyssean.config.settings import load_settings
from odyssean.metrics.baseline import render_markdown, run_baseline
from odyssean.metrics.match_eval import MatchEvalError
from odyssean.metrics.sanity_accuracy import AnswersFileError, SanityAnswers, load_answers
from odyssean.services import metrics as metrics_service
from odyssean.services.metrics import MetricsInputError

DEFAULT_GOLDEN = "docs/evals"
OUT_DIRNAME = "metrics"
JSON_NAME = "baseline.json"
MARKDOWN_NAME = "baseline.md"


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(EXIT_USAGE)


def _command_line(golden: str | None, seed: int, answers: str | None) -> str:
    """The pinned command: inputs only (where the report is written is not an input)."""
    parts = ["odyssean", "metrics", "baseline", "--seed", str(seed)]
    for flag, value in (("--golden", golden), ("--sanity-answers", answers)):
        if value is not None:
            parts += [flag, value]
    return shlex.join(parts)


def baseline_command(golden: str | None, seed: int, out: str | None, answers: str | None) -> None:
    """Run the baseline on the golden directory and write the JSON and Markdown reports."""
    settings = load_settings()
    sanity: SanityAnswers | None = None
    if answers is not None:
        try:
            sanity = load_answers(Path(answers))
        except (AnswersFileError, OSError) as exc:
            raise _fail(f"cannot read sanity answers: {exc}") from exc
    try:
        report = run_baseline(
            Path(golden or DEFAULT_GOLDEN),
            seed=seed,
            command=_command_line(golden, seed, answers),
            settings=settings,
            sanity_answers=sanity,
        )
    except FileNotFoundError as exc:
        raise _fail(str(exc)) from exc
    target = Path(out) if out else settings.data_dir / OUT_DIRNAME
    target.mkdir(parents=True, exist_ok=True)
    (target / JSON_NAME).write_text(report.model_dump_json(indent=2), encoding="utf-8")
    (target / MARKDOWN_NAME).write_text(render_markdown(report), encoding="utf-8", newline="\n")
    typer.echo(f"wrote {target / JSON_NAME} and {target / MARKDOWN_NAME}")


def match_command(
    golden: str | None, seed: int, resamples: int, baseline: str | None, update: bool
) -> None:
    """Run the match harness, print the report and exit non-zero below the committed baseline."""
    try:
        result = metrics_service.match_metrics(
            golden, seed=seed, resamples=resamples, baseline=baseline, update_baseline=update
        )
    except (MetricsInputError, MatchEvalError) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(result.render())
    if not result.passed:
        raise typer.Exit(EXIT_HARD_FAILURE)


def stage_command(name: str, golden: str | None, baseline: str | None, update: bool) -> None:
    """Run `metrics cv-parse` or `metrics pii`; exit 1 when a metric regressed."""
    run = {"cv-parse": metrics_service.cv_parse_metrics, "pii": metrics_service.pii_metrics}[name]
    try:
        result = run(golden, baseline=baseline, update_baseline=update)
    except MetricsInputError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(result.text)
    if not result.passed:
        raise typer.Exit(EXIT_HARD_FAILURE)


def fairness_command(golden: str | None) -> None:
    """Run the fairness probes; exit 1 when the name-swap gate fails."""
    try:
        result = metrics_service.fairness_metrics(golden)
    except MetricsInputError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(result.text)
    if not result.passed:
        raise typer.Exit(EXIT_HARD_FAILURE)
