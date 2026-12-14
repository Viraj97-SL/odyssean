"""FR-21, AC-21: a losing arm still appears in the table and the default stays unchanged."""

from odyssean.evals.manifest import RunManifest
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue
from odyssean.evals.retrieval_decision import evaluate_rule, render_markdown
from odyssean.evals.retrieval_report import build_report
from odyssean.evals.retrieval_runner import COST_PER_1000, NDCG_METRIC

RESAMPLES = 300
QUERIES = [f"q{i}" for i in range(20)]


def _record(arm: str, values: list[float] | None, reason: str | None = None) -> ArmRecord:
    manifest = RunManifest(
        experiment="EXP-019", arm=arm, git_commit="c" * 40, dirty=False, uv_lock_hash="l" * 64,
        python="3.12", os="t", hardware_class="hw", seeds={}, data_hashes={}, models={},
        prompt_hashes={}, command="t", exp_blob_hash="e" * 40, decision_rule_hash="d" * 64,
    )  # fmt: skip
    if values is None:
        outcome = ArmOutcome(status="skipped", reason=reason, metrics=[])
    else:
        mean = sum(values) / len(values)
        metrics = [
            MetricValue(
                name=NDCG_METRIC, value=mean, ci_low=mean - 0.02, ci_high=mean + 0.02, n=20
            ),
            MetricValue(name=COST_PER_1000, value=0.8 if "judge" in arm else 0.0, n=20),
        ]
        outcome = ArmOutcome(
            status="ok", metrics=metrics, per_query=dict(zip(QUERIES, values, strict=True))
        )
    return ArmRecord(run_id=f"EXP-019-{arm}", manifest=manifest, outcome=outcome)


def _wave(base: float, step: float = 0.05) -> list[float]:
    """Per-query values that vary, so the paired differences have a real spread."""
    return [min(1.0, max(0.0, base + step * ((i % 5) - 2))) for i in range(20)]


def test_losing_arm_reported_default_unchanged() -> None:
    """FR-21: a judge arm below BM25 is in the table; no arm meets the rule; default unchanged."""
    bm25 = _wave(0.70)
    records = [
        _record("bm25", bm25),
        _record("sbert", [v - 0.01 * (i % 2) for i, v in enumerate(bm25)]),  # noise around BM25
        _record("jobbert", None, "model unavailable: jobbert: not installed"),
        _record("hybrid_rerank_judge", _wave(0.55)),  # clearly worse
    ]
    report = build_report("EXP-019", records, seed=3, resamples=RESAMPLES)
    decision = evaluate_rule(report)
    assert decision.meeting_rule == ()
    assert decision.default_unchanged is True
    verdicts = {v.arm: v for v in decision.verdicts}
    assert set(verdicts) == {
        "sbert", "jobbert", "hybrid", "hybrid_rerank", "hybrid_rerank_judge",
    }  # fmt: skip
    assert "below" in verdicts["hybrid_rerank_judge"].reason
    assert "not run" in verdicts["hybrid"].reason
    assert "model unavailable" in verdicts["jobbert"].reason
    table = render_markdown(report, decision)
    for arm in ("bm25", "sbert", "jobbert", "hybrid", "hybrid_rerank", "hybrid_rerank_judge"):
        assert f"| {arm} |" in table
    assert "default unchanged" in table.lower()
    assert "model unavailable" in table


def test_winning_arm_is_proposed_not_adopted() -> None:
    """FR-21, FR-22: an arm whose interval excludes zero is proposed; the default still waits."""
    bm25 = _wave(0.60)
    better = [min(1.0, v + 0.15 + 0.01 * (i % 3)) for i, v in enumerate(bm25)]
    records = [_record("bm25", bm25), _record("hybrid", better)]
    report = build_report("EXP-019", records, seed=3, resamples=RESAMPLES)
    decision = evaluate_rule(report)
    assert decision.meeting_rule == ("hybrid",)
    assert decision.default_unchanged is True  # changing it needs ADR-0012 and approval
    assert "ADR-0012" in render_markdown(report, decision)


def test_llm_arm_beating_bm25_but_not_best_deterministic_is_flagged() -> None:
    """FR-21: the extra line shows an LLM arm that adds nothing over the best rule arm."""
    bm25 = _wave(0.55)
    hybrid = [min(1.0, v + 0.20) for v in bm25]
    judge = [min(1.0, v + 0.002 * (1 if i % 2 else -1)) for i, v in enumerate(hybrid)]
    records = [
        _record("bm25", bm25),
        _record("hybrid", hybrid),
        _record("hybrid_rerank_judge", judge),
    ]
    report = build_report("EXP-019", records, seed=3, resamples=RESAMPLES)
    decision = evaluate_rule(report)
    verdict = next(v for v in decision.verdicts if v.arm == "hybrid_rerank_judge")
    assert verdict.meets_rule is True
    assert verdict.beats_best_deterministic is False
    assert "does not beat the best deterministic arm" in render_markdown(report, decision)
