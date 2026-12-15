"""FR-19, FR-21, NFR-1: the EXP-021 judge runner on a tiny synthetic pair set (no net, no keys)."""

import asyncio
import re
from pathlib import Path

import pytest

from odyssean.evals.experiments.judge_arm import ReadThroughClient
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.evals.human_set import IntraRater
from odyssean.evals.judge_calibration import calibrate
from odyssean.evals.judge_decision import (
    build_judge_report,
    evaluate_judge_rule,
    render_judge_markdown,
)
from odyssean.evals.judge_runner import (
    BIAS,
    INTRA_KAPPA,
    INVALID_SHARE,
    KAPPA,
    confusion_name,
    run_judge_arm,
)
from odyssean.evals.manifest import RunManifest
from odyssean.evals.pair_set import PairCandidate, PairQuery, PairSet
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import RecordingClient, RecordingMissError, RecordingStore

RESAMPLES = 200
GRADES = (0, 1, 2, 3, 3, 2, 1, 0)


def _pairs() -> PairSet:
    """Two CVs, eight graded postings each; the posting text carries its grade as `gradeN`."""
    queries = []
    for q in range(2):
        cands = [
            PairCandidate(
                job_id=f"q{q}-j{i}", title="role", text=f"grade{g} u{q}{i} duties", grade=g
            )
            for i, g in enumerate(GRADES)
        ]
        queries.append(PairQuery(query_id=f"q{q}", cv_text=f"cv number {q}", candidates=cands))
    return PairSet(queries=queries)


class _Inner:
    """A stub judge: scores the grade in the prompt, one grade too high on `u01` and unparsable
    on `u14`, so there is one disagreement and one invalid answer."""

    name = "stub-judge"
    enabled = True

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        if "u14" in prompt:
            return LLMResponse(text="I cannot say", cost_usd=0.001)
        grade = int(re.search(r"grade(\d)", prompt).group(1))  # type: ignore[union-attr]
        if "u01" in prompt:
            grade = min(3, grade + 1)
        return LLMResponse(text=f'{{"score": {grade / 3}}}', cost_usd=0.001)


def _client(store: Path, mode: str, inner: _Inner | None = None) -> RecordingClient:
    return RecordingClient(
        store=RecordingStore(store),
        provider="stub",
        model="stub-1",
        mode=mode,  # type: ignore[arg-type]
        inner=inner if mode == "record" else None,
    )


def _manifest(arm: str):  # type: ignore[no-untyped-def]
    def make(models: dict[str, str], prompts: dict[str, str]) -> RunManifest:
        return RunManifest(
            experiment="EXP-021", arm=arm, git_commit="c" * 40, dirty=False, uv_lock_hash="l" * 64,
            python="3.12", os="test", hardware_class="test-hw", seeds={"bootstrap": 1},
            data_hashes={"pairs": "p" * 64}, models=models, prompt_hashes=prompts,
            command="test", exp_blob_hash="e" * 40, decision_rule_hash="d" * 64,
        )  # fmt: skip

    return make


def _run(client: RecordingClient, intra: IntraRater | None = None):  # type: ignore[no-untyped-def]
    return run_judge_arm("judge", _pairs(), client, intra, _manifest("judge"), seed=7,
                         resamples=RESAMPLES)  # fmt: skip


def test_metrics_confusion_bias_and_ceiling(tmp_path: Path) -> None:
    """FR-19: agreement figures, the confusion matrix, bias, invalid share and the ceiling."""
    record = _run(
        _client(tmp_path / "rec", "record", _Inner()), IntraRater(repeats=9, kappa=0.8, pabak=0.9)
    )
    values = {m.name: m for m in record.outcome.metrics}
    human = [g for _ in range(2) for g in GRADES]
    judge = list(human)
    judge[1] = 2  # q0 item 1 is `u01`: human grade 1, the stub says 2
    judge[8 + 4] = 0  # q1 item 4 is `u14`, an invalid answer, counted as grade 0
    expected = calibrate(human, judge, seed=7, resamples=RESAMPLES)
    assert values[KAPPA].value == pytest.approx(expected.kappa.value)
    assert values[BIAS].value == pytest.approx(expected.bias.value)
    assert values["kappa_linear"].value == pytest.approx(expected.kappa_linear.value)
    assert values[INVALID_SHARE].value == pytest.approx(1 / 16)
    assert values["graded_pairs"].value == 16
    assert values["queries"].value == 2
    for h in range(4):
        for j in range(4):
            assert values[confusion_name(h, j)].value == expected.confusion[h][j]
    assert values[INTRA_KAPPA].value == 0.8
    assert values[KAPPA].ci_low is not None
    assert values[KAPPA].ci_high is not None
    assert record.manifest.prompt_hashes["judge"]
    assert record.manifest.models == {"judge": "stub"}


def test_replay_matches_and_a_miss_refuses(tmp_path: Path) -> None:
    """FR-19, NFR-1: replay reproduces the numbers; no recording refuses the run."""
    first = _run(_client(tmp_path / "rec", "record", _Inner()))
    second = _run(_client(tmp_path / "rec", "replay"))
    assert first.outcome.metrics == second.outcome.metrics
    assert first.outcome.per_query == second.outcome.per_query
    with pytest.raises(RunRefusedError, match="recording"):
        _run(_client(tmp_path / "none", "replay"))


def test_read_through_pays_only_for_missing_recordings(tmp_path: Path) -> None:
    """FR-19, NFR-1: a live run reuses recordings that exist and calls the model for the rest."""
    store = tmp_path / "rec"
    warm = _Inner()
    pairs = _pairs()
    first_half = PairSet(queries=pairs.queries[:1])
    run_judge_arm("judge", first_half, _client(store, "record", warm), None, _manifest("judge"),
                  seed=7, resamples=RESAMPLES)  # fmt: skip
    assert warm.calls == 8
    live = _Inner()
    client = ReadThroughClient(_client(store, "replay"), _client(store, "record", live))
    run_judge_arm("judge", pairs, client, None, _manifest("judge"), seed=7, resamples=RESAMPLES)
    assert live.calls == 8  # only the second CV's pairs were new
    with pytest.raises(RecordingMissError):
        asyncio.run(_client(tmp_path / "empty", "replay").complete("x"))


def _record_with_kappa(kappa: float, arm: str = "judge"):  # type: ignore[no-untyped-def]
    from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue

    metrics = [MetricValue(name=KAPPA, value=kappa, ci_low=kappa - 0.1, ci_high=kappa + 0.1, n=50)]
    outcome = ArmOutcome(status="ok", metrics=metrics)
    return ArmRecord(run_id=f"EXP-021-{arm}", manifest=_manifest(arm)({}, {}), outcome=outcome)


def test_rule_kappa_at_least_point_six_and_every_arm_in_the_table() -> None:
    """FR-19, FR-21: kappa 0.6 or more is calibrated; below is not; the unrun arm still shows."""
    low = build_judge_report("EXP-021", [_record_with_kappa(0.59)], resamples=RESAMPLES)
    decision = evaluate_judge_rule(low)
    assert decision.calibrated == ()
    assert decision.default_unchanged is True
    table = render_judge_markdown(low, decision)
    assert "| judge |" in table
    assert "| judge_cross | not run" in table
    assert "uncalibrated" in table
    ok = build_judge_report("EXP-021", [_record_with_kappa(0.6)], resamples=RESAMPLES)
    verdict = evaluate_judge_rule(ok).verdicts[0]
    assert verdict.calibrated
    assert "lower bound below" in verdict.reason
