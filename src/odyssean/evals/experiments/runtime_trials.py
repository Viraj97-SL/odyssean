"""Trials of the EXP-022 runtime arms: one scenario, one seed, one fresh runtime (FR-33, FR-10).

Every trial gets its own model client from `client_for_seed`; the runtime, the tools and the
transcript directory are new each time, so trials share nothing but the recordings. A client
that missed a recording makes the whole run refuse: a miss that the runtime turned into an
`error` outcome must not be scored as a failed trial.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from odyssean.agents.conformance import RuntimeFactory
from odyssean.agents.runtime_scenarios import failed_oracles, scenario_spec, stub_registry
from odyssean.agents.scenarios import Scenario
from odyssean.agents.transcript import read_transcript
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.llm.protocol import LLMClient, LLMError, LLMResponse
from odyssean.llm.recording import (
    Recording,
    RecordingClient,
    RecordingMissError,
    RecordingStore,
)
from odyssean.llm.status_hint import error_detail, hint_for_detail

TRIALS = 5


@dataclass
class Usage:
    """Calls, tokens and cost summed over model responses."""

    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, response: LLMResponse) -> None:
        self.llm_calls += 1
        self.input_tokens += response.input_tokens
        self.output_tokens += response.output_tokens
        self.cost_usd += response.cost_usd


@dataclass
class UsageTally:
    """What one arm used: `live` responses were bought in this run, `recorded` were replayed."""

    live: Usage = field(default_factory=Usage)
    recorded: Usage = field(default_factory=Usage)
    keys: set[str] = field(default_factory=set)  # recording keys the arm read or wrote


class KeyCollectingStore(RecordingStore):
    """A store that notes every key it served or wrote, into a sink owned by one arm."""

    def __init__(self, inner: RecordingStore, sink: set[str]) -> None:
        self._inner, self._sink = inner, sink

    def get(self, key: str) -> Recording | None:
        recording = self._inner.get(key)
        if recording is not None:
            self._sink.add(key)
        return recording

    def put(self, key: str, recording: Recording, sensitive_values: Iterable[str]) -> None:
        self._inner.put(key, recording, sensitive_values)
        self._sink.add(key)


class TrialClient:
    """Replays a recording; with a live client, a miss is recorded by the live client instead."""

    enabled = True

    def __init__(
        self,
        replay: RecordingClient,
        live: RecordingClient | None = None,
        tally: UsageTally | None = None,
    ) -> None:
        self._replay, self._live = replay, live
        self._tally = tally if tally is not None else UsageTally()
        self.missed: list[str] = []
        self.live_failure: str | None = None
        self.name = replay.name

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        try:
            replayed = await self._replay.complete(prompt, max_output_tokens=max_output_tokens)
        except RecordingMissError as exc:
            if self._live is None:
                self.missed.append(str(exc))
                raise
        else:
            self._tally.recorded.add(replayed)
            return replayed
        try:
            response = await self._live.complete(prompt, max_output_tokens=max_output_tokens)
        except LLMError as exc:
            self.live_failure = error_detail(exc)  # a failed call is never recorded
            raise
        self._tally.live.add(response)
        return response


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
    if client.live_failure:
        hint = hint_for_detail(client.live_failure)
        raise RunRefusedError(
            f"a live call failed ({client.live_failure}); the run is not scored"
            + (f": {hint}" if hint else "")
        )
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
