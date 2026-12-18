"""`odyssean eval run EXP-022`: the agent runtime arms, from recordings (FR-14, FR-33, FR-36).

    odyssean eval run EXP-022 --arm <hand-written|pydantic-ai> --recordings <dir>

Replay is the default and a missing recording refuses the run. `--live` records the misses
behind the live guard (printed estimate first, `--approve-usd` must cover it, and the run's call
and cost caps must too). Each arm is stored in the eval store and as a frozen results file under
`docs/evals/agents/results/`.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import typer

from odyssean.agents.loop import MAX_OUTPUT_TOKENS, protocol_prompt
from odyssean.agents.scenarios import ScenarioError
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL
from odyssean.cli.live_options import exit_on_live_refusal
from odyssean.config.settings import LLMSettings, Settings, load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals.experiments.run import BudgetedClient, RunRefusedError
from odyssean.evals.experiments.runtime_decision import decide, recordings_note
from odyssean.evals.experiments.runtime_footprint import FootprintError
from odyssean.evals.experiments.runtime_report import (
    render_table,
    spend_payload,
    write_results,
)
from odyssean.evals.experiments.runtime_run import (
    ARMS,
    ArmUnavailableError,
    estimate_runtime_run,
    load_runtime_scenarios,
    measure_arm,
    runtime_factory,
    trial_seeds,
)
from odyssean.evals.experiments.runtime_trials import (
    ClientForSeed,
    KeyCollectingStore,
    NamedScenario,
    TrialClient,
    UsageTally,
)
from odyssean.evals.manifest import ManifestError, RunManifest, collect_manifest
from odyssean.evals.records import ArmRecord, load_records, make_run_id, save_record
from odyssean.llm.factory import build_llm_client as build_provider_client
from odyssean.llm.live_guard import LiveEstimate, LiveRunRefusedError, start_live_run
from odyssean.llm.protocol import LLMError, LLMUnavailableError
from odyssean.llm.recording import RecordingClient, RecordingStore
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

EXPERIMENT: Final = "EXP-022"
ALL_ARMS: Final = "all"
EXP_DOC: Final = Path("docs") / "experiments" / f"{EXPERIMENT}.md"


class CapTooLowError(LiveRunRefusedError):
    """A configured per-run call or cost cap is below the estimate: the run would stop short."""


@dataclass(frozen=True)
class RuntimeRunOptions:
    arm: str
    recordings: Path
    repo: Path
    evals_root: Path
    seed: int
    live: bool
    approve_usd: float | None


def check_run_caps(settings: LLMSettings, estimate: LiveEstimate) -> None:
    """Refuse when the configured per-run caps could not cover the estimated run."""
    if estimate.calls > settings.max_calls_per_run:
        raise CapTooLowError(
            f"the run needs up to {estimate.calls} calls; raise llm.max_calls_per_run "
            f"(ODYSSEAN_LLM_MAX_CALLS_PER_RUN, now {settings.max_calls_per_run})"
        )
    if estimate.total_usd > settings.max_cost_usd_per_run:
        raise CapTooLowError(
            f"the run may cost up to ${estimate.total_usd:.4f}; raise llm.max_cost_usd_per_run "
            f"(ODYSSEAN_LLM_MAX_COST_USD_PER_RUN, now ${settings.max_cost_usd_per_run:.2f})"
        )


def _replay(store: RecordingStore, settings: LLMSettings, seed: int) -> RecordingClient:
    return RecordingClient(
        store=store,
        provider=settings.provider,
        model=settings.model or "unset",
        prompt_hash=protocol_prompt().sha256,
        sampling={"seed": seed},
    )


SourceForTally = Callable[[UsageTally], ClientForSeed]


def build_client_source(
    settings: Settings, opts: RuntimeRunOptions, scenario_count: int
) -> SourceForTally:
    """Replay clients per seed; with `--live`, misses go to one guarded, recording client.

    The returned factory takes the arm's `UsageTally`, so each arm's spend is counted apart
    while the live guard and its budget are shared by every arm of the run.
    """
    store = RecordingStore(opts.recordings)
    llm = settings.llm
    if not opts.live:
        return lambda tally: (
            lambda seed: TrialClient(
                _replay(KeyCollectingStore(store, tally.keys), llm, seed), tally=tally
            )
        )
    estimate = estimate_runtime_run(llm, scenario_count)
    guarded = start_live_run(
        build_provider_client(llm),
        llm,
        live=True,
        calls=estimate.calls,
        input_tokens_per_call=estimate.input_tokens_per_call,
        output_tokens_per_call=estimate.output_tokens_per_call,
        approval_usd=opts.approve_usd,
        echo=typer.echo,
    )
    check_run_caps(llm, estimate)
    inner = BudgetedClient(guarded)

    def for_tally(tally: UsageTally) -> ClientForSeed:
        def source(seed: int) -> TrialClient:
            arm_store = KeyCollectingStore(store, tally.keys)
            recorder = _replay(arm_store, llm, seed)
            live = RecordingClient(
                store=arm_store,
                provider=recorder.provider,
                model=recorder.model,
                mode="record",
                inner=inner,
                prompt_hash=recorder.prompt_hash,
                sampling=recorder.sampling,
            )
            return TrialClient(recorder, live, tally)

        return source

    return for_tally


def _manifest(
    opts: RuntimeRunOptions,
    settings: Settings,
    arm: str,
    scenarios: list[NamedScenario],
    seeds: list[int],
    command: str,
) -> RunManifest:
    return collect_manifest(
        repo_root=opts.repo,
        exp_doc=opts.repo / EXP_DOC,
        experiment=EXPERIMENT,
        arm=arm,
        seeds={f"trial_{i + 1}": seed for i, seed in enumerate(seeds)},
        data_hashes={f"scenario:{n.key}": n.file_sha256 for n in scenarios},
        models={
            "llm": f"{settings.llm.provider}/{settings.llm.model or 'unset'}",
            "runtime": arm,
        },
        prompt_hashes={"agent_protocol": protocol_prompt().sha256},
        command=command,
        run_settings={
            "mode": "record" if opts.live else "replay",
            "thinking_level": settings.llm.thinking_level,
            "thinking_budget": settings.llm.thinking_budget,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
        },
    )


def _command(opts: RuntimeRunOptions) -> str:
    live = ["--live"] if opts.live else []
    return shlex.join(
        ["odyssean", "eval", "run", EXPERIMENT, "--arm", opts.arm, "--recordings",
         str(opts.recordings), "--seed", str(opts.seed), *live]
    )  # fmt: skip


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code)


def _run_arms(
    opts: RuntimeRunOptions, settings: Settings, arms: list[str]
) -> tuple[list[ArmRecord], dict[str, dict[str, Any]], dict[str, frozenset[str]]]:
    command = _command(opts)
    factories = {arm: runtime_factory(arm) for arm in arms}
    scenarios = load_runtime_scenarios(opts.repo, opts.evals_root)
    seeds = trial_seeds(opts.seed)
    with exit_on_live_refusal():
        source = build_client_source(settings, opts, len(scenarios))
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    lock = opts.repo / "uv.lock"
    spends: dict[str, dict[str, Any]] = {}
    used: dict[str, frozenset[str]] = {}
    done: list[ArmRecord] = []
    for arm in arms:
        manifest = _manifest(opts, settings, arm, scenarios, seeds, command)
        tally = UsageTally()
        outcome = measure_arm(arm, factories[arm], scenarios, seeds, source(tally), lock)
        record = ArmRecord(run_id=make_run_id(manifest), manifest=manifest, outcome=outcome)
        spends[arm] = spend_payload("record" if opts.live else "replay", tally)
        used[arm] = frozenset(tally.keys)
        save_record(engine, record)
        path = write_results(opts.evals_root, record, spends[arm], used[arm], recordings_note(used))
        done.append(record)
        typer.echo(f"{arm}: {outcome.status} ({record.run_id}) -> {path}")
    if len(done) > 1:  # the earlier arm's file gets the note that compares both arms
        for record in done:
            arm = record.manifest.arm
            write_results(opts.evals_root, record, spends[arm], used[arm], recordings_note(used))
    stored = load_records(engine, EXPERIMENT)
    engine.dispose()
    return stored, spends, used


def run_runtime_experiment(opts: RuntimeRunOptions) -> None:
    """Run the chosen arm(s), store and freeze each, print the table and the rule verdict."""
    arms = list(ARMS) if opts.arm == ALL_ARMS else [opts.arm]
    if any(a not in ARMS for a in arms):
        raise _fail(f"error: unknown arm {opts.arm!r}; known: {', '.join(ARMS)}, all", 1)
    try:
        stored, spends, used = _run_arms(opts, load_settings(), arms)
    except (ArmUnavailableError, RunRefusedError) as exc:
        raise _fail(f"refused: {exc}", EXIT_POLICY_REFUSAL) from exc
    except (ScenarioError, ManifestError, FootprintError, LLMError, LLMUnavailableError) as exc:
        raise _fail(f"error: {exc}", EXIT_HARD_FAILURE) from exc
    except OdysseanError as exc:
        raise _fail(f"error: {exc}", EXIT_HARD_FAILURE) from exc
    typer.echo(render_table(stored, decide(stored, used), spends, recordings_note(used)))
