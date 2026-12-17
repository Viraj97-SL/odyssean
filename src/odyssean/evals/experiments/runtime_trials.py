"""Trials of the EXP-022 runtime arms: one scenario, one seed, one fresh runtime (FR-33, FR-10).

Every trial gets its own model client from `client_for_seed`; the runtime, the tools and the
transcript directory are new each time, so trials share nothing but the recordings. A client
that missed a recording makes the whole run refuse: a miss that the runtime turned into an
`error` outcome must not be scored as a failed trial.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from odyssean.agents.conformance import RuntimeFactory
from odyssean.agents.runtime_scenarios import failed_oracles, scenario_spec, stub_registry
from odyssean.agents.scenarios import Scenario
from odyssean.agents.transcript import read_transcript
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.llm.protocol import LLMClient, LLMResponse
from odyssean.llm.recording import RecordingClient, RecordingMissError

TRIALS = 5


class TrialClient:
    """Replays a recording; with a live client, a miss is recorded by the live client instead."""

    enabled = True

    def __init__(self, replay: RecordingClient, live: RecordingClient | None = None) -> None:
        self._replay, self._live = replay, live
        self.missed: list[str] = []
        self.name = replay.name

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        try:
            return await self._replay.complete(prompt, max_output_tokens=max_output_tokens)
        except RecordingMissError as exc:
            if self._live is None:
                self.missed.append(str(exc))
                raise
        return await self._live.complete(prompt, max_output_tokens=max_output_tokens)


@dataclass(frozen=True)
class NamedScenario:
    """A scenario with the key it is reported under, its file hash and the agent's instructions."""

    key: str
    scenario: Scenario
    file_sha256: str
    instructions: str


@dataclass(frozen=True)
class TrialResult:
    scenario: str
    seed: int
    passed: bool
    trace_complete: bool
    outcome: str
    failures: tuple[str, ...]


ClientForSeed = Callable[[int], TrialClient]


def _trace_complete(path: Path, llm_calls: int) -> bool:
    """One record per step, numbered from 1, a closing `final` record, and every LLM call logged."""
    if not path.is_file():
        return False
    records = read_transcript(path)
    steps_ok = [r.step for r in records] == list(range(1, len(records) + 1))
    closed = bool(records) and records[-1].kind == "final" and bool(records[-1].outcome)
    logged = sum(1 for r in records if r.kind == "llm_call")
    return steps_ok and closed and logged == llm_calls


async def run_trial(
    factory: RuntimeFactory, named: NamedScenario, seed: int, client: TrialClient, workdir: Path
) -> TrialResult:
    scenario = named.scenario
    executed: list[str] = []
    run_id = f"{named.key}-s{seed}"
    spec = scenario_spec(scenario, named.instructions)
    runtime = factory(_as_llm(client), stub_registry(scenario, executed), workdir)
    result = await runtime.run(spec, scenario.inputs, run_id=run_id)
    if client.missed:
        raise RunRefusedError(f"missing recording, nothing was run: {client.missed[0]}")
    failures = tuple(failed_oracles(scenario, result, executed))
    return TrialResult(
        scenario=named.key,
        seed=seed,
        passed=not failures,
        trace_complete=_trace_complete(workdir / f"{run_id}.jsonl", result.llm_calls),
        outcome=result.outcome if result.cap is None else f"{result.outcome}:{result.cap}",
        failures=failures,
    )


def _as_llm(client: TrialClient) -> LLMClient:
    """`TrialClient` has every `LLMClient` member; the protocol types `name` as read-only."""
    return cast(LLMClient, client)


async def run_all_trials(
    factory: RuntimeFactory,
    scenarios: list[NamedScenario],
    seeds: list[int],
    client_for_seed: ClientForSeed,
) -> list[TrialResult]:
    """Every scenario for every seed, in a stable order; transcripts go to a temporary folder."""
    results: list[TrialResult] = []
    with tempfile.TemporaryDirectory(prefix="exp022-") as tmp:
        for named in scenarios:
            for seed in seeds:
                workdir = Path(tmp) / named.key / str(seed)
                results.append(
                    await run_trial(factory, named, seed, client_for_seed(seed), workdir)
                )
    return results
