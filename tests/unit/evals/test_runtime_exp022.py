"""FR-33, FR-36, FR-20: EXP-022 replay metrics, refusals, the decision rule and the footprint."""

from pathlib import Path

import pytest

from odyssean.agents.loop import protocol_prompt
from odyssean.config.settings import LLMSettings
from odyssean.evals.experiments import runtime_run
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.evals.experiments.runtime_decision import decide, recordings_note
from odyssean.evals.experiments.runtime_footprint import (
    FootprintError,
    added_by_extra,
    count_code_lines,
    median_import_ms,
)
from odyssean.evals.experiments.runtime_run import (
    estimate_runtime_run,
    measure_arm,
    runtime_factory,
    trial_seeds,
)
from odyssean.evals.experiments.runtime_trials import KeyCollectingStore, TrialClient
from odyssean.evals.manifest import RunManifest
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue
from odyssean.llm.live_guard import PriceUnsetError
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import Recording, RecordingClient, RecordingStore
from runtime_exp_helpers import FAKE_FOOTPRINT, SCRIPTS, record_all, runtime_scenarios

SEEDS = trial_seeds(100)
PRICED = LLMSettings(input_usd_per_mtok=1.5, output_usd_per_mtok=7.5)


@pytest.fixture(autouse=True)
def _no_subprocess_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_run, "measure_footprint", lambda arm, lock, **_: FAKE_FOOTPRINT)


def _source(directory: Path):  # type: ignore[no-untyped-def]
    store = RecordingStore(directory)

    def make(seed: int) -> TrialClient:
        return TrialClient(
            RecordingClient(
                store=store,
                provider="none",
                model="unset",
                prompt_hash=protocol_prompt().sha256,
                sampling={"seed": seed},
            )
        )

    return make


def _measure(arm: str, directory: Path) -> ArmOutcome:
    return measure_arm(
        arm, runtime_factory(arm), runtime_scenarios(), SEEDS, _source(directory), Path("uv.lock")
    )


def _values(outcome: ArmOutcome) -> dict[str, float | None]:
    return {m.name: m.value for m in outcome.metrics}


def test_replay_gives_the_same_metrics_every_time(tmp_path: Path) -> None:
    """AC-32: replay over recordings is deterministic and scores every listed metric."""
    record_all(tmp_path / "rec", SEEDS)
    first, second = (_measure("hand-written", tmp_path / "rec") for _ in range(2))
    assert first == second
    values = _values(first)
    assert values["conformance_passed"] == 6.0
    assert next(m.n for m in first.metrics if m.name == "conformance_passed") == 6
    assert values["scenarios"] == 5.0
    for k in (1, 3, 5):
        assert values[f"pass_at_{k}"] == 1.0
        assert values[f"pass_pow_{k}"] == 1.0
        assert values[f"pass_pow_{k}.loop"] == 1.0
    assert values["trace_completeness"] == 1.0
    assert values["cap_enforced"] == 1.0
    assert {f"cap_enforced.{c}" for c in ("steps", "tokens", "cost", "wall_time")} <= set(values)
    assert set(first.per_query) == {n.key for n in runtime_scenarios()}


def test_a_missing_recording_refuses_the_run(tmp_path: Path) -> None:
    """FR-13: one scenario without recordings refuses; it is never scored as a failed trial."""
    record_all(tmp_path / "rec", SEEDS, skip={"loop"})
    with pytest.raises(RunRefusedError, match="missing recording"):
        _measure("hand-written", tmp_path / "rec")


def test_a_failing_scenario_lowers_pass_pow_but_not_the_run(tmp_path: Path) -> None:
    """FR-12: a recorded answer that breaks an oracle is a failed trial, scored as such."""
    SCRIPTS["normal-completion"][1], saved = (
        '{"final": {"roles": 9}}',
        SCRIPTS["normal-completion"][1],
    )
    try:
        record_all(tmp_path / "rec", SEEDS)
    finally:
        SCRIPTS["normal-completion"][1] = saved
    values = _values(_measure("hand-written", tmp_path / "rec"))
    assert values["pass_pow_3.normal-completion"] == 0.0
    assert values["pass_pow_3"] == pytest.approx(0.8)


def test_both_arms_replay_identical_recorded_output(tmp_path: Path) -> None:
    """EXP-022 dataset: one recording set serves both arms with the same prompts and scores."""
    pytest.importorskip("pydantic_ai", reason="the pydantic-ai arm needs its extra")
    record_all(tmp_path / "rec", SEEDS)
    a = _values(_measure("hand-written", tmp_path / "rec"))
    b = _values(_measure("pydantic-ai", tmp_path / "rec"))
    for name in ("conformance_passed", "pass_pow_3", "pass_at_1", "trace_completeness"):
        assert a[name] == b[name], name


def test_estimate_is_scenarios_times_trials_times_steps_priced() -> None:
    """FR-14: calls = scenarios x 5 trials x 8 steps; the first line names calls, tokens, USD."""
    estimate = estimate_runtime_run(PRICED, 5)
    assert estimate.calls == 5 * 5 * 8
    line = estimate.describe()
    assert line.startswith("estimate: 200 calls, ")
    assert "tokens" in line
    assert line.endswith(f"${estimate.total_usd:.4f}")
    with pytest.raises(PriceUnsetError):
        estimate_runtime_run(LLMSettings(), 5)


def _record(arm: str, **values: float) -> ArmRecord:
    names = {"conformance_passed": 6.0, "code_lines": 250.0, "added_packages": 0.0, **values}
    metrics = [
        MetricValue(name=k, value=v, n=6 if k == "conformance_passed" else 1)
        for k, v in names.items()
    ]
    manifest = RunManifest(
        experiment="EXP-022", arm=arm, git_commit="c", dirty=False, uv_lock_hash="h",
        python="3", os="o", hardware_class="hw", seeds={}, data_hashes={}, models={},
        prompt_hashes={}, command="x", exp_blob_hash="b", decision_rule_hash="d",
    )  # fmt: skip
    return ArmRecord(
        run_id=arm, manifest=manifest, outcome=ArmOutcome(status="ok", metrics=metrics)
    )


def _pair(**b: float) -> list[ArmRecord]:
    a_vals = {"pass_pow_3": 0.8, "pass_pow_3.s1": 0.8, "pass_pow_3.s2": 0.8}
    b_vals = {"pass_pow_3": 0.9, "pass_pow_3.s1": 1.0, "pass_pow_3.s2": 0.8, "added_packages": 3.0}
    return [_record("hand-written", **a_vals), _record("pydantic-ai", **{**b_vals, **b})]


def test_rule_replaces_default_only_when_every_condition_holds() -> None:
    """EXP-022 rule: gain >= 0.05, wins >= losses, size within 10%, at most 5 packages."""
    assert decide(_pair()).replaces_default
    assert decide(_pair()).default == "pydantic-ai"
    assert not decide(_pair(pass_pow_3=0.82)).replaces_default
    assert not decide(_pair(code_lines=300.0)).replaces_default
    assert not decide(_pair(added_packages=10.0)).replaces_default
    assert not decide(_pair(conformance_passed=5.0)).replaces_default
    losing = decide(_pair(**{"pass_pow_3.s1": 0.8, "pass_pow_3.s2": 0.5}))
    assert not losing.conditions["b_wins_at_least_as_many_scenarios_as_it_loses"]
    assert not losing.replaces_default


def test_one_arm_alone_leaves_the_default_and_says_what_is_missing() -> None:
    verdict = decide(_pair()[:1])
    assert not verdict.complete
    assert verdict.default == "hand-written"
    assert "pydantic-ai" in verdict.notes[0]


def test_footprint_helpers(tmp_path: Path) -> None:
    """EXP-022 metrics 4 to 6: line count, median of cold imports, packages from the lock."""
    source = tmp_path / "m.py"
    source.write_text('"""Doc."""\n\n# comment\nx = 1\n\n    # indented comment\ny = 2\n', "utf-8")
    assert count_code_lines(source) == 3
    times = iter([500, 100, 300])
    assert median_import_ms("m", runs=3, once=lambda _m: next(times)) == pytest.approx(0.3)
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "odyssean"\ndependencies = [{ name = "base" }]\n'
        '[package.optional-dependencies]\nfw = [{ name = "fw-lib" }]\n'
        '[[package]]\nname = "base"\n'
        '[[package]]\nname = "fw-lib"\ndependencies = [{ name = "base" }, { name = "extra_dep" }]\n'
        '[[package]]\nname = "extra_dep"\n',
        "utf-8",
    )
    assert added_by_extra(lock, "fw") == ["extra-dep", "fw-lib"]
    with pytest.raises(FootprintError):
        added_by_extra(lock, "missing")


def test_verdict_states_the_scenario_clause_it_computed_and_the_separate_recordings() -> None:
    """The ambiguous clause is printed as computed: up by 0.05 or more vs down at all."""
    verdict = decide(
        _pair(**{"pass_pow_3.s1": 1.0, "pass_pow_3.s2": 0.79}),
        {"hand-written": frozenset({"k1", "k2"}), "pydantic-ai": frozenset({"k1", "k2"})},
    )
    clause = next(n for n in verdict.notes if n.startswith("scenario clause"))
    assert "up by 0.05 or more on 1 scenario(s)" in clause
    assert "down at all on 1" in clause
    assert any("both arms replayed the same 2 recordings" in n for n in verdict.notes)
    assert verdict.conditions["b_wins_at_least_as_many_scenarios_as_it_loses"]
    tiny_drop = decide(_pair(**{"pass_pow_3.s1": 0.84, "pass_pow_3.s2": 0.79}))
    assert not tiny_drop.conditions["b_wins_at_least_as_many_scenarios_as_it_loses"]


def test_recordings_note_identical_sets() -> None:
    keys = frozenset({"a", "b", "c"})
    note = recordings_note({"hand-written": keys, "pydantic-ai": keys})
    assert (
        note
        == "both arms replayed the same 3 recordings: identical model output, as pre-registered"
    )


def test_recordings_note_disjoint_sets() -> None:
    note = recordings_note({"hand-written": frozenset({"a", "b"}), "pydantic-ai": frozenset({"c"})})
    assert note == (
        "each arm used its own recordings (2 and 1); the arms did not see identical model output"
    )


def test_recordings_note_partial_overlap() -> None:
    note = recordings_note(
        {"hand-written": frozenset({"a", "b"}), "pydantic-ai": frozenset({"b", "c", "d"})}
    )
    assert note == (
        "the arms shared 1 of their recordings (2 and 3); model output was only partly identical"
    )


def test_recordings_note_single_arm_states_only_its_count() -> None:
    assert (
        recordings_note({"pydantic-ai": frozenset({"a", "b"})}) == "pydantic-ai used 2 recordings"
    )


def test_key_collecting_store_notes_hits_and_writes_but_not_misses(tmp_path: Path) -> None:
    sink: set[str] = set()
    store = KeyCollectingStore(RecordingStore(tmp_path), sink)
    assert store.get("missing") is None
    assert sink == set()
    response = LLMResponse(text="x", input_tokens=1, output_tokens=1, cost_usd=0.0)
    recording = Recording(
        provider="p", model="m", prompt_hash="", sampling={}, max_output_tokens=None,
        input_hash="h", response=response,
    )  # fmt: skip
    store.put("k1", recording, ())
    assert store.get("k1") is not None
    assert sink == {"k1"}
