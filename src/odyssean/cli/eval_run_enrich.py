"""`odyssean eval run EXP-020`: the enrichment arms (rules, llm, hybrid) over the posting labels.

Replay is the default; the llm and hybrid arms need recordings, and a missing one refuses the run.
`--live` records them behind the live guard (a printed estimate, `--approve-usd`). The rules arm
never touches an LLM. Nothing is downloaded.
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
from odyssean.enrich.hybrid import route
from odyssean.enrich.llm_enrich import (
    MAX_OUTPUT_TOKENS,
    SHORT_MAX_OUTPUT_TOKENS,
    build_enrich_prompt,
    build_short_prompt,
    enrich_prompt_hash,
    short_prompt_hash,
)
from odyssean.evals.enrich_decision import (
    build_enrich_report,
    evaluate_enrich_rule,
    render_enrich_markdown,
)
from odyssean.evals.enrich_set import (
    EnrichSet,
    EnrichSetError,
    build_enrich_set,
    load_enrich_set,
    write_enrich_set,
)
from odyssean.evals.experiments.enrich_arms import (
    ENRICH_LLM_ARMS,
    EXPERIMENT_ARMS,
    SHORT_ARM,
    rules_for,
)
from odyssean.evals.experiments.enrich_runner import run_enrich_arm
from odyssean.evals.experiments.run import RunRefusedError, build_llm_client
from odyssean.evals.manifest import ManifestError
from odyssean.evals.records import load_records, save_record
from odyssean.llm.factory import build_llm_client as build_provider_client
from odyssean.llm.protocol import LLMError
from odyssean.llm.recording import Mode, RecordingClient, RecordingStore
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

ALL_ARMS: Final = "all"
CHARS_PER_TOKEN: Final = 4


def _build_from_labels(opts: RunOptions) -> None:
    try:
        built = build_enrich_set(load_settings().data_dir, opts.evals_root, opts.from_labels or "")
        write_enrich_set(built.enrich_set, opts.data_file)
    except (EnrichSetError, OdysseanError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    typer.echo(
        f"built {opts.data_file}: {len(built.enrich_set.items)} postings, "
        f"{built.unsure_fields} unsure field label(s) left out (local file; do not commit)"
    )


def _workload(data: EnrichSet, arms: list[str]) -> tuple[int, int]:
    """(calls, input tokens per call) the LLM arms would need, for the printed estimate."""
    sizes: list[int] = []
    for item in data.items:
        needs_call = route(rules_for(item), item.title, item.text).any
        prompt_len = len(build_enrich_prompt(item.title, item.text))
        short_len = len(build_short_prompt(item.title, item.text))
        sizes += [prompt_len] * (("llm" in arms) + (("hybrid" in arms) and needs_call))
        sizes += [short_len] * (SHORT_ARM in arms)
    if not sizes:
        return 0, 0
    return len(sizes), math.ceil(sum(sizes) / len(sizes) / CHARS_PER_TOKEN)


def _client(opts: RunOptions, data: EnrichSet, arms: list[str]) -> RecordingClient:
    settings = load_settings()
    mode: Mode = "record" if opts.live else "replay"
    calls, tokens = _workload(data, arms)
    return build_llm_client(
        mode=mode,
        store=RecordingStore(opts.recordings),
        settings=settings.llm,
        inner_factory=lambda: build_provider_client(settings.llm),
        live=opts.live,
        approve_usd=opts.approve_usd,
        calls=calls,
        input_tokens_per_call=tokens,
        output_tokens_per_call=SHORT_MAX_OUTPUT_TOKENS if SHORT_ARM in arms else MAX_OUTPUT_TOKENS,
        echo=typer.echo,
        prompt_hash=short_prompt_hash() if SHORT_ARM in arms else enrich_prompt_hash(),
    )


def run_enrichment(opts: RunOptions) -> None:
    """Run the arms, store each record, print the table and the rule verdict."""
    if opts.from_labels is not None:
        _build_from_labels(opts)
        if opts.build_only:
            return
    elif opts.build_only:
        typer.echo("error: --build-only needs --from-labels", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    known = EXPERIMENT_ARMS[opts.experiment]
    arms = list(known) if opts.arm == ALL_ARMS else [opts.arm]
    if any(a not in known for a in arms):
        typer.echo(f"error: unknown arm {opts.arm!r}; known: {', '.join(known)}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    command = shlex.join(
        ["odyssean", "eval", "run", opts.experiment, "--pairs", str(opts.data_file),
         "--arm", opts.arm, "--recordings", str(opts.recordings), "--seed", str(opts.seed),
         "--resamples", str(opts.resamples), *(["--live"] if opts.live else [])]
    )  # fmt: skip
    settings = load_settings()
    try:
        data, data_hash = load_enrich_set(opts.data_file)
        with exit_on_live_refusal():
            client = _client(opts, data, arms) if ENRICH_LLM_ARMS & set(arms) else None
        engine = ensure_eval_store(settings)
        migrate_eval_store(engine, settings)
        for name in arms:
            make = manifest_factory(
                opts, arm=name, data_hashes={"postings": data_hash}, command=command
            )
            record = run_enrich_arm(
                name, data, client, make, seed=opts.seed, resamples=opts.resamples
            )
            save_record(engine, record)
            typer.echo(f"{name}: {record.outcome.status} ({record.run_id})")
        stored = load_records(engine, opts.experiment)
        engine.dispose()
    except (EnrichSetError, ManifestError, LLMError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    except RunRefusedError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(EXIT_POLICY_REFUSAL) from exc
    report = build_enrich_report(opts.experiment, stored, seed=opts.seed, resamples=opts.resamples)
    typer.echo(render_enrich_markdown(report, evaluate_enrich_rule(report)))
