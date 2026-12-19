"""`odyssean eval run EXP-023`: both agents against their deterministic baselines (FR-49).

    odyssean eval run EXP-023 --recordings DIR                       # replay, stores the results
    odyssean eval run EXP-023 --recordings DIR --live --approve-usd N --only hide-1 --trial 1

Replay is the default and a missing recording (model answer or board check) refuses the run.
`--live` records misses behind the live guard (printed estimate, approval, per-run caps) and, to
keep every estimate small, takes the scenarios to run with `--only` and the trials with `--trial`;
such a partial run only records and stores nothing. A full replay stores one record per arm in the
eval store; `odyssean eval freeze-results EXP-023` then writes the committed results file.
"""

from __future__ import annotations

import asyncio
import shlex
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import typer

from odyssean.agents.analyst.spec import ANALYST_CAPS, analyst_prompt
from odyssean.agents.board_recording import (
    RecordingVerifier,
    load_recordings,
    recordings_sha256,
)
from odyssean.agents.discovery_agent import DISCOVERY_CAPS, INSTRUCTIONS_FILE
from odyssean.agents.loop import MAX_OUTPUT_TOKENS
from odyssean.agents.proposals import ProposalStore
from odyssean.cli.agent_discover import _build_verifier, known_employers
from odyssean.cli.eval_run_runtime import CapTooLowError, check_run_caps
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, EXIT_USAGE
from odyssean.cli.live_options import exit_on_live_refusal
from odyssean.config.settings import Settings, load_settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals.experiments.agents_report import render_table, write_proposals
from odyssean.evals.experiments.agents_run import (
    ANALYST,
    DISCOVERY,
    EXPERIMENT,
    Measurement,
    Outcomes,
    build_outcomes,
    measure_analyst,
    measure_discovery,
    trial_seeds,
)
from odyssean.evals.experiments.agents_scenarios import (
    NEW_CANDIDATES_FILE,
    AnalystScenario,
    DiscoveryScenario,
    ScenarioDataError,
    analyst_scenarios,
    discovery_scenarios,
)
from odyssean.evals.experiments.run import BudgetedClient, RunRefusedError
from odyssean.evals.experiments.runtime_trials import KeyCollectingStore, TrialClient, UsageTally
from odyssean.evals.manifest import ManifestError, RunManifest, collect_manifest
from odyssean.evals.records import ArmRecord, make_run_id, save_record
from odyssean.llm.factory import build_llm_client as build_provider_client
from odyssean.llm.live_guard import estimate_live_run, start_live_run
from odyssean.llm.protocol import LLMError, LLMUnavailableError
from odyssean.llm.recording import RecordingClient, RecordingStore
from odyssean.prompts.loader import load_prompt
from odyssean.seed import seed_path
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

EXP_DIR: Final = Path("docs") / "experiments"
AGENTS_DIR: Final = Path("agents") / "exp023"
EST_TOKENS: Final = {DISCOVERY: (6000, 512), ANALYST: (6000, 1024)}


@dataclass(frozen=True)
class AgentsRunOptions:
    recordings: Path
    repo: Path
    evals_root: Path
    live: bool
    approve_usd: float | None
    only: tuple[str, ...]
    trials: tuple[int, ...]
    propose: bool


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code)


def _prompt_hash(agent: str) -> str:
    return load_prompt(*INSTRUCTIONS_FILE).sha256 if agent == DISCOVERY else analyst_prompt().sha256


def _selected[T: (DiscoveryScenario, AnalystScenario)](
    scenarios: list[T], only: tuple[str, ...]
) -> list[T]:
    return [s for s in scenarios if not only or s.scenario_id in only]


def _calls_per_run(agent: str, scenario: DiscoveryScenario | AnalystScenario) -> int:
    if isinstance(scenario, DiscoveryScenario):
        wanted = 3 * len(scenario.candidates) + 1
        return min(wanted, DISCOVERY_CAPS.max_llm_calls)
    return ANALYST_CAPS.max_llm_calls


def _registry_matches(settings: Settings, scenarios: list[DiscoveryScenario]) -> bool:
    """The local registry must hold the seed employers the scenarios treat as known."""
    local = {e.name.casefold() for e in known_employers(settings)}
    wanted = {e.name.casefold() for s in scenarios if s.kind == "new" for e in s.known}
    return wanted <= local


def _client_source(
    settings: Settings,
    store: RecordingStore,
    tally: UsageTally,
    inner: BudgetedClient | None,
) -> Callable[[str, int], TrialClient]:
    llm = settings.llm
    keyed = KeyCollectingStore(store, tally.keys)

    def make(agent: str, seed: int, mode: str) -> RecordingClient:
        return RecordingClient(
            store=keyed,
            provider=llm.provider,
            model=llm.model or "unset",
            mode="record" if mode == "record" else "replay",
            inner=inner if mode == "record" else None,
            prompt_hash=_prompt_hash(agent),
            sampling={"seed": seed},
        )

    def for_agent(agent: str, seed: int) -> TrialClient:
        live = make(agent, seed, "record") if inner is not None else None
        return TrialClient(make(agent, seed, "replay"), live, tally)

    return for_agent


def _guard(
    settings: Settings,
    opts: AgentsRunOptions,
    agent: str,
    runs_calls: int,
) -> BudgetedClient:
    tokens_in, tokens_out = EST_TOKENS[agent]
    estimate = estimate_live_run(
        settings.llm,
        calls=runs_calls,
        input_tokens_per_call=tokens_in,
        output_tokens_per_call=tokens_out,
    )
    guarded = start_live_run(
        build_provider_client(settings.llm),
        settings.llm,
        live=True,
        calls=estimate.calls,
        input_tokens_per_call=tokens_in,
        output_tokens_per_call=tokens_out,
        approval_usd=opts.approve_usd,
        echo=typer.echo,
    )
    check_run_caps(settings.llm, estimate)
    return BudgetedClient(guarded)


def _temp_store(settings: Settings, root: Path) -> ProposalStore:
    scratch = settings.model_copy(update={"data_dir": root})
    engine = ensure_eval_store(scratch)
    migrate_eval_store(engine, scratch)
    return ProposalStore(engine, deterministic_ids=True)


def _manifest(
    opts: AgentsRunOptions,
    settings: Settings,
    arm: str,
    seeds: list[int],
    digests: dict[str, str],
    command: str,
) -> RunManifest:
    prompts = {
        "discovery_agent": _prompt_hash(DISCOVERY),
        "analyst_commentary": _prompt_hash(ANALYST),
    }
    return collect_manifest(
        repo_root=opts.repo,
        exp_doc=opts.repo / EXP_DIR / f"{EXPERIMENT}.md",
        experiment=EXPERIMENT,
        arm=arm,
        seeds={f"trial_{i + 1}": seed for i, seed in enumerate(seeds)},
        data_hashes=digests,
        models={"llm": f"{settings.llm.provider}/{settings.llm.model or 'unset'}"},
        prompt_hashes=prompts,
        command=command,
        run_settings={
            "mode": "record" if opts.live else "replay",
            "thinking_level": settings.llm.thinking_level,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
        },
    )


def _command(opts: AgentsRunOptions) -> str:
    parts = ["odyssean", "eval", "run", EXPERIMENT, "--recordings", str(opts.recordings)]
    return shlex.join(parts)


def _digests(opts: AgentsRunOptions, exp_dir: Path, boards: Path) -> dict[str, str]:
    from odyssean.evals.experiments.agents_scenarios import scenarios_digest

    weeks = opts.evals_root / "analyst" / "weeks.jsonl"
    return {
        "discovery_scenarios": scenarios_digest(seed_path(), exp_dir / NEW_CANDIDATES_FILE),
        "board_recordings": recordings_sha256(boards),
        "analyst_weeks": scenarios_digest(weeks),
    }


def _store_records(
    settings: Settings,
    opts: AgentsRunOptions,
    outcomes: Outcomes,
    seeds: list[int],
    digests: dict[str, str],
) -> list[ArmRecord]:
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    records: list[ArmRecord] = []
    for arm, outcome in sorted(outcomes.arms.items()):
        manifest = _manifest(opts, settings, arm, seeds, digests, _command(opts))
        record = ArmRecord(run_id=make_run_id(manifest), manifest=manifest, outcome=outcome)
        save_record(engine, record)
        records.append(record)
        typer.echo(f"{arm}: {outcome.status} ({record.run_id})")
    engine.dispose()
    return records


def _spend_line(tally: UsageTally) -> str:
    live, rec = tally.live, tally.recorded
    return (
        f"spend this run: {live.llm_calls} live call(s), {live.input_tokens} in / "
        f"{live.output_tokens} out tokens, ${live.cost_usd:.4f}; replayed from recordings: "
        f"{rec.llm_calls} call(s), ${rec.cost_usd:.4f}"
    )


def _echo_runs(done: Measurement) -> None:
    for arm, d_runs in done.discovery.items():
        for run in d_runs:
            found = ", ".join(sorted(b.name for b in run.accepted)) or "none"
            typer.echo(
                f"discovery {run.scenario_id} {arm} seed={run.seed}: {run.outcome}, "
                f"{run.llm_calls} call(s), ${run.cost_usd:.4f}, {run.fetches} fetch(es); "
                f"accepted: {found}"
            )
    for arm, a_runs in done.analyst.items():
        for a_run in a_runs:
            typer.echo(
                f"analyst {a_run.scenario_id} {arm} seed={a_run.seed}: {a_run.status}, "
                f"{a_run.llm_calls} call(s), ${a_run.cost_usd:.4f}, "
                f"{a_run.numbers_checked} verified figure(s), {a_run.claims} claim(s)"
            )


async def _measure(
    discovery: list[DiscoveryScenario],
    analyst: list[AnalystScenario],
    verifier: RecordingVerifier,
    store: ProposalStore,
    client_for: Callable[[str, int], TrialClient],
    seeds: list[int],
) -> Measurement:
    out = Measurement()
    await measure_discovery(discovery, verifier, store, client_for, seeds, out)
    await measure_analyst(analyst, store, client_for, seeds, out)
    return out


def run_agents_experiment(opts: AgentsRunOptions) -> None:
    """Run the selected scenarios; a full replay stores and prints the comparison."""
    settings = load_settings()
    exp_dir = opts.evals_root / AGENTS_DIR
    boards_path = exp_dir / "boards.json"
    try:
        all_d = discovery_scenarios(seed_path(), exp_dir)
        all_a = analyst_scenarios(opts.evals_root / "analyst")
    except (ScenarioDataError, OSError) as exc:
        raise _fail(f"error: {exc}", EXIT_HARD_FAILURE) from exc
    partial = bool(opts.only) or opts.live
    disc, anal = _selected(all_d, opts.only), _selected(all_a, opts.only)
    if not disc and not anal:
        raise _fail(f"error: no scenario matches {', '.join(opts.only)}", EXIT_USAGE)
    seeds_all = trial_seeds()
    seeds = [seeds_all[i - 1] for i in opts.trials] if opts.trials else seeds_all
    if opts.live and disc and anal:
        raise _fail(
            "error: record one agent at a time (select its scenarios with --only)", EXIT_USAGE
        )
    if opts.live and disc and not _registry_matches(settings, disc):
        raise _fail(
            "error: the local registry lacks the seed employers; run `odyssean employers seed`",
            EXIT_HARD_FAILURE,
        )
    tally = UsageTally()
    inner: BudgetedClient | None = None
    try:
        if opts.live:
            agent = DISCOVERY if disc else ANALYST
            planned = sum(_calls_per_run(agent, s) for s in (disc or anal)) * len(seeds)
            with exit_on_live_refusal():
                inner = _guard(settings, opts, agent, planned)
        verifier = RecordingVerifier(
            boards_path, _build_verifier(settings) if opts.live and disc else None
        )
        with tempfile.TemporaryDirectory(prefix="exp023-") as tmp:
            store = _temp_store(settings, Path(tmp))
            client_for = _client_source(settings, RecordingStore(opts.recordings), tally, inner)
            try:
                done = asyncio.run(_measure(disc, anal, verifier, store, client_for, seeds))
            finally:
                store.engine.dispose()  # Windows cannot delete a database file that is open
    except (RunRefusedError, CapTooLowError) as exc:
        raise _fail(f"refused: {exc}", EXIT_POLICY_REFUSAL) from exc
    except (ManifestError, LLMError, LLMUnavailableError, OdysseanError) as exc:
        raise _fail(f"error: {exc}", EXIT_HARD_FAILURE) from exc
    typer.echo(_spend_line(tally))
    if partial:
        runs = sum(len(v) for v in done.discovery.values()) + sum(
            len(v) for v in done.analyst.values()
        )
        _echo_runs(done)
        typer.echo(f"recorded and measured {runs} run(s); nothing stored (partial run).")
        return
    _finish(settings, opts, done, all_d, all_a, seeds, boards_path, exp_dir)


def _finish(
    settings: Settings,
    opts: AgentsRunOptions,
    done: Measurement,
    all_d: list[DiscoveryScenario],
    all_a: list[AnalystScenario],
    seeds: list[int],
    boards_path: Path,
    exp_dir: Path,
) -> None:
    boards = load_recordings(boards_path)
    outcomes = build_outcomes(done, all_d, all_a, boards, len(seeds))
    try:
        digests = _digests(opts, exp_dir, boards_path)
        _store_records(settings, opts, outcomes, seeds, digests)
    except ManifestError as exc:
        raise _fail(f"error: {exc}", EXIT_HARD_FAILURE) from exc
    arms = outcomes.arms
    typer.echo(
        render_table(
            "Agent A, employer discovery",
            arms["discovery-baseline"],
            arms["discovery-agent"],
            outcomes.discovery_verdict,
        )
    )
    typer.echo(
        render_table(
            "Agent B, Westwatch analyst",
            arms["analyst-baseline"],
            arms["analyst-agent"],
            outcomes.analyst_verdict,
        )
    )
    if opts.propose:
        engine = ensure_eval_store(settings)
        migrate_eval_store(engine, settings)
        counts = write_proposals(ProposalStore(engine), done.discovery, all_d)
        engine.dispose()
        typer.echo(f"pending employer proposals written to the local eval store: {counts}")
    typer.echo("next: `odyssean eval freeze-results EXP-023`, then `odyssean eval report`")
