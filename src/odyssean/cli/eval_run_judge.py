"""`odyssean eval run EXP-021`: the judge-calibration arms over the graded relevance pairs.

Replay is the default and needs a recording for every pair; a missing one refuses the run.
`--live` records behind the live guard (a printed estimate, `--approve-usd`) and reuses any
recording that already exists, so only pairs without one are paid for (the estimate is an upper
bound). `judge_cross` is the same run with another model configured in the environment.
"""

from __future__ import annotations

import math
import shlex
from typing import Final

import typer

from odyssean.cli.eval_run_options import RunOptions, manifest_factory
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL
from odyssean.cli.live_options import exit_on_live_refusal
from odyssean.config.settings import load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals.experiments.judge_arm import JUDGE_ARM_NAMES, ReadThroughClient
from odyssean.evals.experiments.retrieval_arms import CompletionClient, candidate_job
from odyssean.evals.experiments.run import RunRefusedError, build_llm_client
from odyssean.evals.human_set import IntraRater, read_manifest
from odyssean.evals.judge_decision import (
    build_judge_report,
    evaluate_judge_rule,
    render_judge_markdown,
)
from odyssean.evals.judge_runner import run_judge_arm
from odyssean.evals.manifest import ManifestError
from odyssean.evals.pair_set import PairSet, PairSetError, load_pair_set
from odyssean.evals.pair_set_build import build_pair_set, write_pair_set
from odyssean.evals.records import load_records, save_record
from odyssean.llm.factory import build_llm_client as build_provider_client
from odyssean.llm.protocol import LLMError
from odyssean.llm.recording import RecordingClient, RecordingStore
from odyssean.match.judge import MAX_OUTPUT_TOKENS, build_judge_prompt
from odyssean.match.text import job_text
from odyssean.metrics.golden import HUMAN_DIR
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

ALL_ARMS: Final = "all"
DEFAULT_SET: Final = "relevance"
CHARS_PER_TOKEN: Final = 4


def _set_name(opts: RunOptions) -> str:
    return opts.from_labels or DEFAULT_SET


def _build_from_labels(opts: RunOptions) -> None:
    try:
        built = build_pair_set(load_settings().data_dir, opts.evals_root, _set_name(opts))
        write_pair_set(built.pair_set, opts.data_file)
    except (PairSetError, OdysseanError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    count = sum(len(q.candidates) for q in built.pair_set.queries)
    typer.echo(
        f"built {opts.data_file}: {len(built.pair_set.queries)} queries, {count} graded pairs, "
        f"{built.unsure_skipped} unsure skipped (local file; do not commit)"
    )


def _workload(pairs: PairSet) -> tuple[int, int]:
    """(calls, input tokens per call): one call for every graded pair."""
    sizes = [
        len(build_judge_prompt(q.cv_text, job_text(candidate_job(c)).text))
        for q in pairs.queries
        for c in q.candidates
    ]
    return len(sizes), math.ceil(sum(sizes) / len(sizes) / CHARS_PER_TOKEN)


def _client(opts: RunOptions, pairs: PairSet) -> CompletionClient:
    settings = load_settings()
    store = RecordingStore(opts.recordings)
    calls, tokens = _workload(pairs)
    client = build_llm_client(
        mode="record" if opts.live else "replay",
        store=store,
        settings=settings.llm,
        inner_factory=lambda: build_provider_client(settings.llm),
        live=opts.live,
        approve_usd=opts.approve_usd,
        calls=calls,
        input_tokens_per_call=tokens,
        output_tokens_per_call=MAX_OUTPUT_TOKENS,
        echo=typer.echo,
    )
    if not opts.live:
        return client
    replay = RecordingClient(
        store=store, provider=settings.llm.provider, model=settings.llm.model or "unset"
    )
    return ReadThroughClient(replay, client)


def _intra_rater(opts: RunOptions) -> IntraRater | None:
    root = opts.evals_root / HUMAN_DIR / _set_name(opts)
    if not (root / "manifest.json").is_file():
        typer.echo(f"note: no frozen manifest in {root}; the intra-rater ceiling is left out")
        return None
    return read_manifest(root).intra_rater


def _run_settings(opts: RunOptions) -> dict[str, str | int | None]:
    """What changes the judge's answers besides the prompt: replay or record, and thinking."""
    llm = load_settings().llm
    return {
        "mode": "record" if opts.live else "replay",
        "thinking_level": llm.thinking_level,
        "thinking_budget": llm.thinking_budget,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
    }


def run_judge_calibration(opts: RunOptions) -> None:
    """Run the judge arms, store each record, print the table and the rule verdict."""
    if opts.from_labels is not None:
        _build_from_labels(opts)
        if opts.build_only:
            return
    elif opts.build_only:
        typer.echo("error: --build-only needs --from-labels", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    arms = ["judge"] if opts.arm == ALL_ARMS else [opts.arm]
    if any(a not in JUDGE_ARM_NAMES for a in arms):
        typer.echo(
            f"error: unknown arm {opts.arm!r}; known: {', '.join(JUDGE_ARM_NAMES)}", err=True
        )
        raise typer.Exit(EXIT_HARD_FAILURE)
    command = shlex.join(
        ["odyssean", "eval", "run", opts.experiment, "--pairs", str(opts.data_file),
         "--arm", opts.arm, "--recordings", str(opts.recordings), "--seed", str(opts.seed),
         "--resamples", str(opts.resamples), *(["--live"] if opts.live else [])]
    )  # fmt: skip
    settings = load_settings()
    try:
        pairs, pairs_hash = load_pair_set(opts.data_file)
        intra = _intra_rater(opts)
        with exit_on_live_refusal():
            client = _client(opts, pairs)
        engine = ensure_eval_store(settings)
        migrate_eval_store(engine, settings)
        for name in arms:
            make = manifest_factory(
                opts,
                arm=name,
                data_hashes={"pairs": pairs_hash},
                command=command,
                run_settings=_run_settings(opts),
            )
            record = run_judge_arm(
                name, pairs, client, intra, make, seed=opts.seed, resamples=opts.resamples
            )
            save_record(engine, record)
            typer.echo(f"{name}: {record.outcome.status} ({record.run_id})")
        stored = load_records(engine, opts.experiment)
        engine.dispose()
    except (PairSetError, ManifestError, LLMError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    except RunRefusedError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(EXIT_POLICY_REFUSAL) from exc
    report = build_judge_report(opts.experiment, stored, seed=opts.seed, resamples=opts.resamples)
    typer.echo(render_judge_markdown(report, evaluate_judge_rule(report)))
