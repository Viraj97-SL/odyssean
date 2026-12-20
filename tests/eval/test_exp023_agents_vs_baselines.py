"""FR-49 (AC-51): EXP-023 reports each agent and its baseline side by side, with intervals.

The first test records scripted stub answers and stub boards, then replays them offline, so it
shows the whole path (record, replay, score, intervals, verdicts) with no network and no spend.
SYNTHETIC: the world, the boards and the scripted models are invented; the figures say nothing
about any real agent. The committed live recordings are checked in the second part of the file.
"""

from collections.abc import Callable
from pathlib import Path

from discovery_world import (
    NEW_EMPLOYERS,
    NO_BOARD,
    NON_UK,
    REGISTERED,
    SEED,
    build_world,
    known_employers,
    stub_agent_llm,
)

from agent_stubs import ScriptedLLM, final_reply, tool_reply
from analyst_helpers import PREV, WEEK, Refs, sample_cells
from odyssean.agents.board_recording import RecordingVerifier, load_recordings
from odyssean.agents.discovery_baseline import Candidate
from odyssean.agents.discovery_metrics import StubVerifier, hide_split
from odyssean.agents.proposals import ProposalStore
from odyssean.config.settings import Settings
from odyssean.evals.experiments.agents_run import (
    Measurement,
    build_outcomes,
    measure_analyst,
    measure_discovery,
)
from odyssean.evals.experiments.agents_scenarios import (
    AnalystScenario,
    DiscoveryScenario,
    name_key,
)
from odyssean.evals.experiments.runtime_trials import TrialClient, UsageTally
from odyssean.evals.records import ArmOutcome
from odyssean.llm.protocol import LLMClient
from odyssean.llm.recording import RecordingClient, RecordingStore
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

SEEDS = [1, 2]
Maker = Callable[[str, int], TrialClient]


def _store(tmp_path: Path) -> ProposalStore:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return ProposalStore(engine, deterministic_ids=True)


def _discovery_scenarios() -> list[DiscoveryScenario]:
    visible, hidden = hide_split(known_employers(), seed=SEED)
    truth = {name_key(e.name): (str(e.ats_vendor), str(e.board_slug)) for e in hidden}
    new_names = [n for n, _, _ in NEW_EMPLOYERS] + [NON_UK[0], NO_BOARD]
    return [
        DiscoveryScenario(
            "hide-1", "hide", tuple(visible), tuple(Candidate(name=e.name) for e in hidden), truth
        ),
        DiscoveryScenario(
            "new-1",
            "new",
            tuple(known_employers()),
            tuple(Candidate(name=n) for n in new_names),
            {},
        ),
    ]


def _analyst_scenarios() -> list[AnalystScenario]:
    cells = tuple(sample_cells())
    return [
        AnalystScenario("a-faithful", WEEK, "d", cells),
        AnalystScenario("a-wrong", WEEK, "d", cells),
    ]


def _recorder(tmp_path: Path, scripts: list[ScriptedLLM] | None) -> Maker:
    """Replay-first clients over one store; with scripts, misses are answered and recorded."""
    store = RecordingStore(tmp_path / "recordings")
    queue = list(scripts or [])
    tally = UsageTally()
    made = [0]

    def make(_agent: str, seed: int) -> TrialClient:
        made[0] += 1  # runs of different scenarios can share a prompt; the run number splits them
        run_number = made[0]

        def client(mode: str, inner: LLMClient | None) -> RecordingClient:
            return RecordingClient(
                store=store,
                provider="stub",
                model="m",
                mode="record" if mode == "record" else "replay",
                inner=inner,
                prompt_hash="p",
                sampling={"seed": seed, "run": run_number},
            )

        live = client("record", queue.pop(0)) if queue else None
        return TrialClient(client("replay", None), live, tally)

    return make


def _discovery_scripts(scenarios: list[DiscoveryScenario]) -> list[ScriptedLLM]:
    world = build_world()
    return [stub_agent_llm(list(s.candidates), world) for s in scenarios for _ in SEEDS]


def _analyst_scripts() -> list[ScriptedLLM]:
    refs = Refs()
    scripts: list[ScriptedLLM] = []
    for number in ("460", "999"):  # the second claims a figure no tool returned
        claim = {"text": f"Open roles were {number}, up 15%.", "refs": [refs.opened, refs.change]}
        reply = final_reply(week=WEEK, paragraphs=[{"claims": [claim]}])
        for _ in SEEDS:
            scripts.append(
                ScriptedLLM(
                    [
                        tool_reply("get_metric", week=WEEK, metric="open_roles"),
                        tool_reply(
                            "compare_weeks", from_week=PREV, to_week=WEEK, metric="open_roles"
                        ),
                        reply,
                    ]
                )
            )
    return scripts


async def _measure(
    tmp_path: Path, record: bool, d: list[DiscoveryScenario], a: list[AnalystScenario]
) -> Measurement:
    boards = tmp_path / "boards.json"
    verifier = RecordingVerifier(boards, StubVerifier(build_world()) if record else None)
    make = _recorder(tmp_path, [*_discovery_scripts(d), *_analyst_scripts()] if record else None)
    out = Measurement()
    store = _store(tmp_path / ("rec" if record else "rep"))
    await measure_discovery(d, verifier, store, make, SEEDS, out)
    await measure_analyst(a, store, make, SEEDS, out)
    return out


def _metric(outcome: ArmOutcome, name: str) -> tuple[float | None, float | None, float | None]:
    found = next(m for m in outcome.metrics if m.name == name)
    return found.value, found.ci_low, found.ci_high


async def test_side_by_side_with_intervals(tmp_path: Path) -> None:
    """AC-51: both agents and both baselines are reported with 95% intervals and paired
    differences; recorded answers and boards replay offline to identical numbers."""
    d, a = _discovery_scenarios(), _analyst_scenarios()
    recorded = await _measure(tmp_path, True, d, a)
    replayed = await _measure(tmp_path, False, d, a)  # no inner clients: a miss would raise
    boards = load_recordings(tmp_path / "boards.json")
    first = build_outcomes(recorded, d, a, boards, len(SEEDS))
    again = build_outcomes(replayed, d, a, boards, len(SEEDS))
    assert first.arms == again.arms  # record then replay is reproducible
    assert set(first.arms) == {
        "discovery-baseline", "discovery-agent", "analyst-baseline", "analyst-agent"
    }  # fmt: skip
    for arm, outcome in first.arms.items():
        for metric in outcome.metrics:
            if (
                metric.ci_low is not None
                and metric.ci_high is not None
                and metric.value is not None
            ):
                assert metric.ci_low <= metric.value <= metric.ci_high, (arm, metric.name)
    agent_d, base_d = first.arms["discovery-agent"], first.arms["discovery-baseline"]
    for name in ("paired_diff_accept_all", "paired_diff_accept_hidden", "paired_diff_accept_new"):
        value, low, high = _metric(agent_d, name)
        assert None not in (value, low, high)
    assert _metric(base_d, "usd_per_accepted")[0] == 0.0  # no model, no model cost
    assert (_metric(agent_d, "usd_per_accepted")[0] or 0.0) > 0.0
    # the scripted agent knows the unguessable slug, so it covers more of the new names
    assert (_metric(agent_d, "paired_diff_accept_new")[0] or 0.0) > 0.0


async def test_analyst_yield_and_rule(tmp_path: Path) -> None:
    """The rule needs a reliable yield first: a draft with an invented figure is not delivered."""
    d, a = _discovery_scenarios(), _analyst_scenarios()
    out = build_outcomes(await _measure(tmp_path, True, d, a), d, a, {}, len(SEEDS))
    agent, base = out.arms["analyst-agent"], out.arms["analyst-baseline"]
    assert _metric(base, "yield")[0] == 1.0  # the template always delivers
    assert _metric(agent, "yield")[0] == 0.5  # one faithful scenario, one invented figure
    assert _metric(agent, "raw_faithfulness_rate")[0] == 0.5
    assert out.analyst_verdict.beats_baseline is False
    assert out.analyst_verdict.conditions["yield_pass_pow_3_at_least_floor"] is False


def test_registry_in_scenarios_is_the_stub_world() -> None:
    """Guard on the test's own data: the hidden employers are registered in the stub world."""
    registered = {name for name, _, _ in REGISTERED}
    for scenario in _discovery_scenarios():
        if scenario.kind == "hide":
            assert {c.name for c in scenario.candidates} <= registered


def test_committed_recordings_and_frozen_results_agree() -> None:
    """EXP-023: frozen verdicts match the rule, and the board recordings hold no titles."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "docs" / "evals" / "agents"
    frozen = json.loads((root / "results" / "EXP-023.json").read_text(encoding="utf-8"))
    metrics = frozen["metrics"]
    assert metrics["discovery-agent.agent_better_than_baseline"] == 0.0
    assert metrics["analyst-agent.agent_better_than_baseline"] == 0.0
    assert list((root / "exp023" / "recordings").glob("*.json"))
    boards = json.loads((root / "exp023" / "boards.json").read_text(encoding="utf-8"))
    assert "titles" not in json.dumps(boards).lower()
