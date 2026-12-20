"""EXP-023 orchestration: run the selected scenarios of both agents and their baselines.

Replay is the default: every model answer and every board check must already be recorded, and a
miss refuses the run. In record mode misses go to the live clients (behind the live guard, built
by the CLI). Nothing here knows about settings or the command line; the caller passes a client
factory and a board verifier.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final

from odyssean.agents.board_recording import BoardMissError, RecordingVerifier
from odyssean.agents.discovery_verify import BoardCheck
from odyssean.agents.proposals import ProposalStore
from odyssean.evals.experiments.agents_analyst_metrics import analyst_verdict
from odyssean.evals.experiments.agents_analyst_metrics import arm_outcome as analyst_outcome
from odyssean.evals.experiments.agents_discovery_metrics import (
    Verdict,
    discovery_verdict,
    make_metric,
)
from odyssean.evals.experiments.agents_discovery_metrics import arm_outcome as discovery_outcome
from odyssean.evals.experiments.agents_runs import (
    AGENT,
    BASELINE,
    AnalystRun,
    DiscoveryRun,
    run_analyst_agent,
    run_analyst_baseline,
    run_discovery_agent,
    run_discovery_baseline,
)
from odyssean.evals.experiments.agents_scenarios import AnalystScenario, DiscoveryScenario
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.evals.experiments.runtime_trials import TrialClient
from odyssean.evals.records import ArmOutcome

EXPERIMENT: Final = "EXP-023"
TRIALS: Final = 3
BASE_SEED: Final = 20261219
DISCOVERY: Final = "discovery"
ANALYST: Final = "analyst"
ClientFor = Callable[[str, int], TrialClient]  # (agent, seed) -> client


def trial_seeds(count: int = TRIALS, base: int = BASE_SEED) -> list[int]:
    return [base + i for i in range(count)]


@dataclass
class Measurement:
    """Every run made, by agent and arm."""

    discovery: dict[str, list[DiscoveryRun]] = field(
        default_factory=lambda: {BASELINE: [], AGENT: []}
    )
    analyst: dict[str, list[AnalystRun]] = field(default_factory=lambda: {BASELINE: [], AGENT: []})


async def measure_discovery(
    scenarios: Sequence[DiscoveryScenario],
    verifier: RecordingVerifier,
    store: ProposalStore,
    client_for: ClientFor,
    seeds: Sequence[int],
    out: Measurement,
) -> None:
    for scenario in scenarios:
        try:
            out.discovery[BASELINE].append(await run_discovery_baseline(scenario, verifier, store))
            for seed in seeds:
                client = client_for(DISCOVERY, seed)
                out.discovery[AGENT].append(
                    await run_discovery_agent(scenario, verifier, store, client, seed)
                )
        except BoardMissError as exc:
            raise RunRefusedError(f"missing board recording, nothing was run: {exc}") from exc
        finally:
            verifier.flush()


async def measure_analyst(
    scenarios: Sequence[AnalystScenario],
    store: ProposalStore,
    client_for: ClientFor,
    seeds: Sequence[int],
    out: Measurement,
) -> None:
    for scenario in scenarios:
        out.analyst[BASELINE].append(run_analyst_baseline(scenario))
        for seed in seeds:
            client = client_for(ANALYST, seed)
            out.analyst[AGENT].append(await run_analyst_agent(scenario, store, client, seed))


@dataclass(frozen=True)
class Outcomes:
    """The four arm outcomes, keyed by arm name, and the two verdicts."""

    arms: dict[str, ArmOutcome]
    discovery_verdict: Verdict
    analyst_verdict: Verdict


def _with_verdict(outcome: ArmOutcome, verdict: Verdict) -> ArmOutcome:
    flag = make_metric("agent_better_than_baseline", 1.0 if verdict.beats_baseline else 0.0, 1)
    return outcome.model_copy(update={"metrics": [*outcome.metrics, flag]})


def build_outcomes(
    measurement: Measurement,
    discovery: Sequence[DiscoveryScenario],
    analyst: Sequence[AnalystScenario],
    boards: dict[str, BoardCheck],
    trials: int,
) -> Outcomes:
    """Score both agents against their baselines over everything that was run."""
    base_d = discovery_outcome(measurement.discovery[BASELINE], discovery, boards)
    agent_d = discovery_outcome(
        measurement.discovery[AGENT], discovery, boards, base_values=base_d.per_query
    )
    d_verdict = discovery_verdict(agent_d, base_d)
    base_a = analyst_outcome(measurement.analyst[BASELINE], trials)
    base_figures = {
        sid: next(
            (m.value or 0.0 for m in base_a.metrics if m.name == f"figures_per_attempt.{sid}"), 0.0
        )
        for sid in base_a.per_query
    }
    agent_a = analyst_outcome(measurement.analyst[AGENT], trials, base_figures=base_figures)
    a_verdict = analyst_verdict(agent_a)
    arms = {
        "discovery-baseline": base_d,
        "discovery-agent": _with_verdict(agent_d, d_verdict),
        "analyst-baseline": base_a,
        "analyst-agent": _with_verdict(agent_a, a_verdict),
    }
    return Outcomes(arms, d_verdict, a_verdict)
