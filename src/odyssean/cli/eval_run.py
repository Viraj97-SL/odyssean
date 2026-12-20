"""`odyssean eval run`: run one arm (or all) of an EXP and store the records (FR-15).

EXP-022 (agent runtime arms) has its own runner and needs no `--pairs`; see `eval_run_runtime`.

Replay is the default and needs recordings for the judge arm; `--live` records them, only with
`--approve-usd` covering the printed estimate. Arms whose models are not pinned are stored as
skipped records; nothing is downloaded.
"""

from __future__ import annotations

import math
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Final

import typer

from odyssean.cli.eval_run_agents import AgentsRunOptions, run_agents_experiment
from odyssean.cli.eval_run_enrich import run_enrichment
from odyssean.cli.eval_run_judge import run_judge_calibration
from odyssean.cli.eval_run_options import RunOptions
from odyssean.cli.eval_run_runtime import RuntimeRunOptions, run_runtime_experiment
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, EXIT_USAGE
from odyssean.cli.live_options import ApprovalOption, LiveOption, exit_on_live_refusal
from odyssean.config.settings import Settings, load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals.experiments.retrieval_arms import (
    ARM_NAMES,
    LLM_ARMS,
    Backends,
    candidate_job,
    default_backends,
)
from odyssean.evals.experiments.run import RunRefusedError, build_llm_client
from odyssean.evals.manifest import ManifestError, RunManifest, collect_manifest
from odyssean.evals.pair_set import PairSet, PairSetError, load_pair_set
from odyssean.evals.pair_set_build import build_pair_set, write_pair_set
from odyssean.evals.records import ArmRecord, load_records, save_record
from odyssean.evals.retrieval_decision import evaluate_rule, render_markdown
from odyssean.evals.retrieval_report import build_report
from odyssean.evals.retrieval_runner import ManifestFactory, run_retrieval_arm
from odyssean.evals.retrieval_stats import DEFAULT_RESAMPLES, DEFAULT_SEED
from odyssean.llm.factory import build_llm_client as build_provider_client
from odyssean.llm.protocol import LLMError
from odyssean.llm.recording import Mode, RecordingClient, RecordingStore
from odyssean.match.judge import MAX_OUTPUT_TOKENS, build_judge_prompt
from odyssean.match.text import job_text
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

ALL_ARMS: Final = "all"
RUNTIME_EXPERIMENT: Final = "EXP-022"
AGENTS_EXPERIMENT: Final = "EXP-023"
_EXPERIMENT_RUNNERS: Final[dict[str, Callable[[RunOptions], None]]] = {
    "EXP-020": run_enrichment,
    "EXP-024": run_enrichment,
    "EXP-021": run_judge_calibration,
}
_RECORDINGS_DIRS: Final = {"EXP-020": "postings", "EXP-024": "postings"}
CHARS_PER_TOKEN: Final = 4
EXP_DIR: Final = Path("docs") / "experiments"


def _default_recordings(experiment: str) -> Path:
    return Path("docs/evals/human") / _RECORDINGS_DIRS.get(experiment, "pairs") / "recordings"


def _build_from_labels(set_name: str, evals_root: Path, target: Path) -> None:
    """Write the local pair file from the frozen human labels and the text cache."""
    try:
        built = build_pair_set(load_settings().data_dir, evals_root, set_name)
        write_pair_set(built.pair_set, target)
    except (PairSetError, OdysseanError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    count = sum(len(q.candidates) for q in built.pair_set.queries)
    typer.echo(
        f"built {target}: {len(built.pair_set.queries)} queries, {count} graded pairs, "
        f"{built.unsure_skipped} unsure skipped (local file; do not commit)"
    )


def _judge_workload(pairs: PairSet, window: int) -> tuple[int, int]:
    """(calls, input tokens per call) the judge arm would need, for the printed estimate."""
    sizes: list[int] = []
    for query in pairs.queries:
        for cand in query.candidates[:window]:
            posting = job_text(candidate_job(cand)).text
            sizes.append(len(build_judge_prompt(query.cv_text, posting)))
    if not sizes:
        return 0, 0
    return len(sizes), math.ceil(sum(sizes) / len(sizes) / CHARS_PER_TOKEN)


def _judge_client(
    settings: Settings,
    pairs: PairSet,
    *,
    recordings: Path,
    live: bool,
    approve_usd: float | None,
) -> RecordingClient:
    mode: Mode = "record" if live else "replay"
    calls, tokens = _judge_workload(pairs, settings.matching.llm_judge_k)
    return build_llm_client(
        mode=mode,
        store=RecordingStore(recordings),
        settings=settings.llm,
        inner_factory=lambda: build_provider_client(settings.llm),
        live=live,
        approve_usd=approve_usd,
        calls=calls,
        input_tokens_per_call=tokens,
        output_tokens_per_call=MAX_OUTPUT_TOKENS,
        echo=typer.echo,
    )


def _manifest_factory(
    *,
    repo: Path,
    exp_doc: Path,
    experiment: str,
    arm: str,
    pairs_hash: str,
    seed: int,
    command: str,
) -> ManifestFactory:
    def make(models: dict[str, str], prompt_hashes: dict[str, str]) -> RunManifest:
        return collect_manifest(
            repo_root=repo,
            exp_doc=exp_doc,
            experiment=experiment,
            arm=arm,
            seeds={"bootstrap": seed},
            data_hashes={"pairs": pairs_hash},
            models=models,
            prompt_hashes=prompt_hashes,
            command=command,
        )

    return make


def eval_run(
    experiment: Annotated[str, typer.Argument(help="EXP id, for example EXP-019.")],
    pairs: Annotated[
        Path | None,
        typer.Option(
            "--pairs",
            help="Local input JSON: the pair set, or the posting set for EXP-020 "
            "(never committed; output with --from-labels). Not used by EXP-022 and EXP-023.",
        ),
    ] = None,
    from_labels: Annotated[
        str | None,
        typer.Option("--from-labels", help="Build --pairs from this frozen human set first."),
    ] = None,
    evals_root: Annotated[
        Path, typer.Option("--evals-root", help="The docs/evals folder holding human/.")
    ] = Path("docs/evals"),
    build_only: Annotated[
        bool, typer.Option("--build-only", help="With --from-labels: write the pair file, stop.")
    ] = False,
    arm: Annotated[str, typer.Option("--arm", help=f"One of {', '.join(ARM_NAMES)}, or all.")] = (
        ALL_ARMS
    ),
    recordings: Annotated[
        Path | None,
        typer.Option("--recordings", help="LLM recordings dir (default: the set's recordings)."),
    ] = None,
    repo: Annotated[Path, typer.Option("--repo", help="Repository root.")] = Path(),
    seed: Annotated[int, typer.Option("--seed")] = DEFAULT_SEED,
    resamples: Annotated[int, typer.Option("--resamples", min=100)] = DEFAULT_RESAMPLES,
    only: Annotated[
        list[str] | None,
        typer.Option("--only", help="EXP-023: run only this scenario id (repeatable)."),
    ] = None,
    trial: Annotated[
        list[int] | None,
        typer.Option("--trial", min=1, help="EXP-023: run only this trial number (repeatable)."),
    ] = None,
    propose: Annotated[
        bool,
        typer.Option("--propose", help="EXP-023: leave accepted new boards as pending proposals."),
    ] = False,
    live: LiveOption = False,
    approve_usd: ApprovalOption = None,
) -> None:
    """Run arms over the pair set, store each record, print the table and the rule verdicts."""
    if experiment == RUNTIME_EXPERIMENT:
        run_runtime_experiment(
            RuntimeRunOptions(
                arm, recordings or evals_root / "agents" / "recordings", repo, evals_root, seed,
                live, approve_usd,
            )
        )  # fmt: skip
        return
    if experiment == AGENTS_EXPERIMENT:
        run_agents_experiment(
            AgentsRunOptions(
                recordings or evals_root / "agents" / "exp023" / "recordings", repo, evals_root,
                live, approve_usd, tuple(only or ()), tuple(trial or ()), propose,
            )
        )  # fmt: skip
        return
    if pairs is None:
        typer.echo(f"error: --pairs is required for {experiment}", err=True)
        raise typer.Exit(EXIT_USAGE)
    other = _EXPERIMENT_RUNNERS.get(experiment)
    if other is not None:
        other(
            RunOptions(
                experiment, pairs, from_labels, evals_root, build_only, arm,
                recordings or _default_recordings(experiment), repo, seed, resamples, live,
                approve_usd,
            )
        )  # fmt: skip
        return
    recordings = recordings or _default_recordings(experiment)
    if from_labels is not None:
        _build_from_labels(from_labels, evals_root, pairs)
        if build_only:
            return
    elif build_only:
        typer.echo("error: --build-only needs --from-labels", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    arms = list(ARM_NAMES) if arm == ALL_ARMS else [arm]
    command = shlex.join(
        ["odyssean", "eval", "run", experiment, "--pairs", str(pairs), "--arm", arm,
         "--recordings", str(recordings), "--seed", str(seed), "--resamples", str(resamples),
         *(["--live"] if live else [])]
    )  # fmt: skip
    if any(a not in ARM_NAMES for a in arms):
        typer.echo(f"error: unknown arm {arm!r}; known: {', '.join(ARM_NAMES)}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    settings = load_settings()
    try:
        pair_set, pairs_hash = load_pair_set(pairs)
        with exit_on_live_refusal():
            judge = (
                _judge_client(
                    settings, pair_set, recordings=recordings, live=live, approve_usd=approve_usd
                )
                if LLM_ARMS & set(arms)
                else None
            )
        backends: Backends = default_backends(settings, judge)
        engine = ensure_eval_store(settings)
        migrate_eval_store(engine, settings)
        exp_doc = repo / EXP_DIR / f"{experiment}.md"
        for name in arms:
            make = _manifest_factory(
                repo=repo, exp_doc=exp_doc, experiment=experiment, arm=name,
                pairs_hash=pairs_hash, seed=seed, command=command,
            )  # fmt: skip
            record: ArmRecord = run_retrieval_arm(
                name, pair_set, backends, make, seed=seed, resamples=resamples
            )
            save_record(engine, record)
            typer.echo(f"{name}: {record.outcome.status} ({record.run_id})")
        stored = load_records(engine, experiment)
        engine.dispose()
    except (PairSetError, ManifestError, LLMError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    except RunRefusedError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(EXIT_POLICY_REFUSAL) from exc
    report = build_report(experiment, stored, seed=seed, resamples=resamples)
    typer.echo(render_markdown(report, evaluate_rule(report)))
