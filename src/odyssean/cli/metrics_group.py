"""The `metrics` group: evaluation harnesses and baseline metrics.

Kept apart from `groups` so the weekly commands (`db`, `employers`, ...) never import the
evaluation code behind these commands (FR-51).
"""

from __future__ import annotations

from typing import Annotated

import typer

from odyssean.cli.metrics import baseline_command, fairness_command, match_command, stage_command
from odyssean.cli.metrics_apply import apply_answers_command, apply_map_command

metrics_app = typer.Typer(help="Evaluation harnesses and baseline metrics.", no_args_is_help=True)


@metrics_app.command("baseline")
def metrics_baseline(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    seed: Annotated[int, typer.Option(help="Random seed.")] = 0,
    out: Annotated[str | None, typer.Option(help="Output directory for the reports.")] = None,
    sanity_answers: Annotated[
        str | None,
        typer.Option(
            help="JSON of labeller answers on the sanity subset ({task: {labeller: ...}})."
        ),
    ] = None,
) -> None:
    """Run the baseline harness and write baseline.json and baseline.md (FR-34)."""
    baseline_command(golden, seed, out, sanity_answers)


@metrics_app.command("apply-map")
def metrics_apply_map(
    forms: Annotated[
        str | None, typer.Option(help="Mock ATS form packs (default tests/fixtures/apply).")
    ] = None,
    seed: Annotated[int, typer.Option(help="Random seed for the bootstrap intervals.")] = 0,
    out: Annotated[str | None, typer.Option(help="Directory for apply_map.json.")] = None,
    baseline: Annotated[
        str | None, typer.Option(help="Committed baseline; exit 1 if accuracy regresses.")
    ] = None,
    write_baseline: Annotated[
        str | None, typer.Option(help="Write a baseline from this run to this file.")
    ] = None,
) -> None:
    """Replay the mock ATS forms against the field mapper (FR-29)."""
    apply_map_command(forms, seed, out, baseline, write_baseline)


@metrics_app.command("apply-answers")
def metrics_apply_answers(
    set_dir: Annotated[
        str | None, typer.Option("--set", help="Eval set (default docs/evals/apply_answers).")
    ] = None,
    seed: Annotated[int, typer.Option(help="Random seed for the bootstrap intervals.")] = 0,
    sanity_floor: Annotated[
        float, typer.Option(help="Minimum verifier accuracy on the sanity subset.")
    ] = 0.9,
    out: Annotated[str | None, typer.Option(help="Directory for apply_answers.json.")] = None,
) -> None:
    """Score free-text answer groundedness; fails on any fabricated gating answer (FR-30)."""
    apply_answers_command(set_dir, seed, sanity_floor, out)


@metrics_app.command("match")
def metrics_match(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    seed: Annotated[int, typer.Option(help="Random seed.")] = 0,
    resamples: Annotated[int, typer.Option(min=10, help="Bootstrap resamples.")] = 500,
    baseline: Annotated[
        str | None,
        typer.Option(help="Committed baseline JSON (default: <golden>/match/baseline.json)."),
    ] = None,
    update_baseline: Annotated[
        bool, typer.Option("--update-baseline", help="Write the current nDCG@10 as the baseline.")
    ] = False,
) -> None:
    """Rank the synthetic posting pools and report nDCG@10, P@10, Recall@50 and MAP (FR-33)."""
    match_command(golden, seed, resamples, baseline, update_baseline)


_BASELINE_HELP = "Committed baseline JSON (default: <golden>/<set>/baseline.json)."
_UPDATE_HELP = "Write the current numbers as the baseline instead of gating."


@metrics_app.command("cv-parse")
def metrics_cv_parse(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    baseline: Annotated[str | None, typer.Option(help=_BASELINE_HELP)] = None,
    update_baseline: Annotated[bool, typer.Option("--update-baseline", help=_UPDATE_HELP)] = False,
) -> None:
    """Parser accuracy per CV template on the synthetic CVs (FR-34)."""
    stage_command("cv-parse", golden, baseline, update_baseline)


@metrics_app.command("pii")
def metrics_pii(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
    baseline: Annotated[str | None, typer.Option(help=_BASELINE_HELP)] = None,
    update_baseline: Annotated[bool, typer.Option("--update-baseline", help=_UPDATE_HELP)] = False,
) -> None:
    """PII recall, precision and F2 against known spans (FR-34)."""
    stage_command("pii", golden, baseline, update_baseline)


@metrics_app.command("fairness")
def metrics_fairness(
    golden: Annotated[str | None, typer.Option(help="Golden-set directory.")] = None,
) -> None:
    """Name-swap probes (gate) and pronoun, year and gap swaps (warn only) (FR-27)."""
    fairness_command(golden)
