"""One run of an EXP-023 arm: a discovery batch or an analyst week, as plain result rows.

Each function runs a single arm on a single scenario through the shipped code (the same gate,
verifier, checker and runtime the CLI uses) and returns what the metrics need. A replay that
misses a recording, or a live call that fails, refuses the whole experiment instead of being
scored as a failed run (see `check_clean`).
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from odyssean.agents.analyst.baseline import template_commentary
from odyssean.agents.analyst.checker import check_draft
from odyssean.agents.analyst.ledger import Ledger
from odyssean.agents.analyst.run import AnalystOutcome, run_analyst
from odyssean.agents.analyst.source import StaticMetricSource
from odyssean.agents.board_recording import RecordingVerifier
from odyssean.agents.discovery_agent import discovery_spec
from odyssean.agents.discovery_arms import run_agent_arm, run_baseline_arm
from odyssean.agents.discovery_baseline import AcceptedBoard
from odyssean.agents.proposals import ProposalStore
from odyssean.evals.experiments.agents_scenarios import AnalystScenario, DiscoveryScenario
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.evals.experiments.runtime_trials import TrialClient
from odyssean.llm.protocol import LLMClient
from odyssean.llm.status_hint import hint_for_detail

BASELINE: Final = "baseline"
AGENT: Final = "agent"


@dataclass(frozen=True)
class DiscoveryRun:
    scenario_id: str
    arm: str
    seed: int | None
    accepted: tuple[AcceptedBoard, ...]
    fetches: int
    cost_usd: float
    llm_calls: int
    outcome: str


@dataclass(frozen=True)
class AnalystRun:
    scenario_id: str
    arm: str
    seed: int | None
    status: str
    parsed: bool
    delivered: bool
    claims: int
    claims_with_violations: int
    numbers_checked: int
    cost_usd: float
    llm_calls: int


def check_clean(client: TrialClient | None, verifier: RecordingVerifier | None) -> None:
    """Refuse the experiment on a missing recording or a failed live call; never score it."""
    if client is not None and client.missed:
        raise RunRefusedError(f"missing recording, nothing was run: {client.missed[0]}")
    if client is not None and client.live_failure:
        hint = hint_for_detail(client.live_failure)
        raise RunRefusedError(
            f"a live call failed ({client.live_failure}); the run is not scored"
            + (f": {hint}" if hint else "")
        )
    if verifier is not None and verifier.misses:
        raise RunRefusedError(f"missing board recording, nothing was run: {verifier.misses[0]}")


async def run_discovery_baseline(
    scenario: DiscoveryScenario, verifier: RecordingVerifier, store: ProposalStore
) -> DiscoveryRun:
    outcome = await run_baseline_arm(
        verifier=verifier,
        store=store,
        candidates=scenario.candidates,
        known=scenario.known,
        run_id=f"{scenario.scenario_id}-{BASELINE}",
    )
    check_clean(None, verifier)
    return DiscoveryRun(
        scenario.scenario_id, BASELINE, None, outcome.accepted, outcome.fetches, 0.0, 0, "completed"
    )


async def run_discovery_agent(
    scenario: DiscoveryScenario,
    verifier: RecordingVerifier,
    store: ProposalStore,
    client: TrialClient,
    seed: int,
) -> DiscoveryRun:
    llm: LLMClient = client
    outcome = await run_agent_arm(
        llm=llm,
        verifier=verifier,
        store=store,
        candidates=scenario.candidates,
        known=scenario.known,
        run_id=f"{scenario.scenario_id}-{AGENT}-s{seed}",
        spec=discovery_spec(),
    )
    check_clean(client, verifier)
    result = outcome.result
    ended = "error" if result is None else result.outcome
    calls = 0 if result is None else result.llm_calls
    return DiscoveryRun(
        scenario.scenario_id, AGENT, seed, outcome.accepted, outcome.fetches,
        outcome.llm_cost_usd, calls, ended,
    )  # fmt: skip


def run_analyst_baseline(scenario: AnalystScenario) -> AnalystRun:
    source = StaticMetricSource(scenario.cells)
    ledger = Ledger()
    draft = template_commentary(source, ledger, scenario.week)
    report = check_draft(draft, ledger)
    status = "draft_saved" if report.passed else "checker_rejected"
    return AnalystRun(
        scenario.scenario_id, BASELINE, None, status,
        True, report.passed, report.claims, report.claims_with_violations,
        report.numbers_checked, 0.0, 0,
    )  # fmt: skip


def _analyst_row(scenario: AnalystScenario, seed: int, outcome: AnalystOutcome) -> AnalystRun:
    report = outcome.report
    run = outcome.run
    return AnalystRun(
        scenario_id=scenario.scenario_id,
        arm=AGENT,
        seed=seed,
        status=outcome.status,
        parsed=outcome.status in {"draft_saved", "checker_rejected"},
        delivered=outcome.status == "draft_saved",
        claims=report.claims if report else 0,
        claims_with_violations=report.claims_with_violations if report else 0,
        numbers_checked=report.numbers_checked if report and report.passed else 0,
        cost_usd=run.cost_usd if run else 0.0,
        llm_calls=run.llm_calls if run else 0,
    )


async def run_analyst_agent(
    scenario: AnalystScenario, store: ProposalStore, client: TrialClient, seed: int
) -> AnalystRun:
    llm: LLMClient = client
    with tempfile.TemporaryDirectory(prefix="exp023-analyst-") as tmp:
        outcome = await run_analyst(
            llm,
            StaticMetricSource(scenario.cells),
            store,
            week=scenario.week,
            data_dir=Path(tmp),
            run_id=f"{scenario.scenario_id}-{AGENT}-s{seed}",
        )
    check_clean(client, None)
    return _analyst_row(scenario, seed, outcome)
