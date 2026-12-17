"""`eval sample`: draw the labelling sets from the LOCAL jobs database (SPEC-005 FR-1..FR-3).

Refuses (exit 3) a PostgreSQL URL and any database outside `data_dir`. Prints counts only.
"""

from __future__ import annotations

from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL
from odyssean.cli.wiring import load_registry
from odyssean.config.settings import load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals.sampling.reader import SamplingRefusedError, open_local_readonly
from odyssean.evals.sampling.run import SampleSizes, build_samples


def sample_command(
    seed: Annotated[
        int, typer.Option(help="Seed: the same seed and corpus give the same sample.")
    ] = 0,
    postings: Annotated[int, typer.Option(min=1, help="About how many postings.")] = 200,
    pairs: Annotated[int, typer.Option(min=2, help="About how many duplicate pairs.")] = 100,
    per_persona: Annotated[int, typer.Option(min=2, help="CV-job pairs per persona.")] = 50,
    database: Annotated[
        str | None, typer.Option(help="A local SQLite file inside data_dir (default: yours).")
    ] = None,
) -> None:
    """Draw the postings, duplicate pairs and CV-job pairs to label."""
    settings = load_settings()
    try:
        engine = open_local_readonly(settings, database)
    except SamplingRefusedError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_POLICY_REFUSAL) from exc
    registry = load_registry(settings)
    policies = {sid: registry.policy(sid).publication for sid in registry.source_ids()}
    try:
        samples = build_samples(
            engine,
            policies,
            settings.data_dir,
            seed=seed,
            sizes=SampleSizes(postings, pairs, per_persona),
        )
    except OdysseanError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    finally:
        engine.dispose()
    for name, sample in samples.items():
        arms = f" (pool arms: {', '.join(sample.arms_used)})" if sample.arms_used else ""
        typer.echo(
            f"{name}: {len(sample.items)} items, {len(sample.repeats)} repeats{arms}; "
            f"corpus {sample.corpus_id[:12]}"
        )
