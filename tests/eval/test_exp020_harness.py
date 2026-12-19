"""FR-17, FR-21, NFR-1: the EXP-020 arm runner on a tiny synthetic posting set (no net, no keys)."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from odyssean.evals.enrich_decision import (
    MAX_COST_USD_PER_1000,
    build_enrich_report,
    evaluate_enrich_rule,
    render_enrich_markdown,
)
from odyssean.evals.enrich_set import EnrichItem, EnrichSet
from odyssean.evals.experiments.enrich_arms import ENRICH_ARM_NAMES
from odyssean.evals.experiments.enrich_runner import COST_PER_1000, run_enrich_arm
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.evals.labels import SalaryLabel
from odyssean.evals.manifest import RunManifest
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import RecordingClient, RecordingStore

RESAMPLES = 200
CALL_COST = 0.002
SALARY = SalaryLabel(
    stated=True, min=Decimal(70000), max=Decimal(70000), currency="GBP", period="year"
)
NOT_STATED = SalaryLabel(stated=False)
ITEMS = [
    EnrichItem(item_id="a", job_id="a", title="Senior Machine Learning Engineer",
               text="tok1 Pay £70,000 per annum.", role_family="ml_engineer",
               seniority="senior", salary=SALARY),
    EnrichItem(item_id="b", job_id="b", title="Prompt Whisperer", text="tok2 Craft prompts.",
               role_family="ai_engineer", seniority="mid"),
    EnrichItem(item_id="c", job_id="c", title="Data Scientist",
               text="tok3 Model things. Annual bonus £5,000.", role_family="data_scientist",
               seniority="junior", salary=NOT_STATED),
    EnrichItem(item_id="d", job_id="d", title="Account Manager", text="tok4 Sell.",
               role_family="other", seniority="senior"),
    EnrichItem(item_id="e", job_id="e", title="Junior Data Engineer", text="tok5 Pipelines.",
               role_family="data_engineer", seniority="junior"),
]  # fmt: skip
NO_PAY = {"stated": False}
ANSWERS = {
    "tok1": {"role_family": "data_engineer", "seniority": "senior",
             "salary": {"stated": True, "min": 70000, "max": 70000, "currency": "GBP",
                        "period": "year"}},
    "tok2": {"role_family": "ai_engineer", "seniority": "mid", "salary": NO_PAY},
    "tok3": {"role_family": "data_scientist", "seniority": "junior", "salary": NO_PAY},
    "tok4": {"role_family": "research", "seniority": "senior", "salary": NO_PAY},
}  # fmt: skip


class _Inner:
    name = "stub-enricher"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        for token, answer in ANSWERS.items():
            if token in prompt:
                return LLMResponse(text=json.dumps(answer), cost_usd=CALL_COST)
        return LLMResponse(text="this is not json", cost_usd=CALL_COST)  # tok5: invalid


def _client(store: Path, mode: str) -> RecordingClient:
    return RecordingClient(
        store=RecordingStore(store),
        provider="stub",
        model="stub-1",
        mode=mode,  # type: ignore[arg-type]
        inner=_Inner() if mode == "record" else None,
    )


def _manifest(arm: str):  # type: ignore[no-untyped-def]
    def make(models: dict[str, str], prompts: dict[str, str]) -> RunManifest:
        return RunManifest(
            experiment="EXP-020", arm=arm, git_commit="c" * 40, dirty=False, uv_lock_hash="l" * 64,
            python="3.12", os="test", hardware_class="test-hw", seeds={"bootstrap": 1},
            data_hashes={"postings": "p" * 64}, models=models, prompt_hashes=prompts,
            command="test", exp_blob_hash="e" * 40, decision_rule_hash="d" * 64,
        )  # fmt: skip

    return make


def _run_all(client: RecordingClient) -> list[ArmRecord]:
    return [
        run_enrich_arm(a, EnrichSet(items=ITEMS), client, _manifest(a), seed=7, resamples=RESAMPLES)
        for a in ENRICH_ARM_NAMES
    ]


def _values(record: ArmRecord) -> dict[str, float]:
    return {m.name: m.value for m in record.outcome.metrics if m.value is not None}


def test_arms_metrics_and_cost(tmp_path: Path) -> None:
    """FR-17: accuracy and macro-F1 per field (routed/unrouted), routed share, cost per 1,000."""
    rules, llm, hybrid = _run_all(_client(tmp_path / "rec", "record"))
    r, lm, h = _values(rules), _values(llm), _values(hybrid)
    assert r["role_family.all.accuracy"] == pytest.approx(0.8)
    assert r["seniority.all.accuracy"] == pytest.approx(0.4)
    assert r["salary.all.accuracy"] == pytest.approx(1.0)
    assert lm["role_family.all.accuracy"] == pytest.approx(0.6)
    assert lm["seniority.all.accuracy"] == pytest.approx(1.0)
    assert h["role_family.all.accuracy"] == pytest.approx(0.8)
    assert h["seniority.all.accuracy"] == pytest.approx(1.0)
    for values in (r, lm, h):  # the routed set comes from the rules, so it is the same per arm
        assert values["role_family.routed_share"] == pytest.approx(0.4)
        assert values["seniority.routed_share"] == pytest.approx(0.6)
        assert values["salary.routed_share"] == pytest.approx(0.5)
    assert (r["role_family.routed.accuracy"], r["role_family.unrouted.accuracy"]) == (0.5, 1.0)
    assert lm["role_family.routed.accuracy"] == pytest.approx(0.5)
    assert lm["role_family.unrouted.accuracy"] == pytest.approx(2 / 3)
    assert h["role_family.unrouted.accuracy"] == pytest.approx(1.0)
    assert 0.0 <= r["seniority.all.macro_f1"] <= h["seniority.all.macro_f1"] <= 1.0
    assert r[COST_PER_1000] == 0.0
    assert lm[COST_PER_1000] == pytest.approx(5 * CALL_COST / 5 * 1000)
    assert h[COST_PER_1000] == pytest.approx(3 * CALL_COST / 5 * 1000)  # b, c and d are routed
    assert (r["llm_calls_per_1000_postings"], lm["llm_calls_per_1000_postings"]) == (0.0, 1000.0)
    assert h["llm_calls_per_1000_postings"] == pytest.approx(600.0)
    assert (r["schema_fallbacks"], lm["schema_fallbacks"], h["schema_fallbacks"]) == (0, 1, 0)
    assert llm.manifest.prompt_hashes["enrich_classify"]
    assert rules.manifest.prompt_hashes == {}
    cost = next(m for m in llm.outcome.metrics if m.name == COST_PER_1000)
    assert cost.ci_low is not None
    assert cost.ci_high is not None
    assert cost.ci_low <= (cost.value or 0) <= cost.ci_high


def test_replay_reproduces_the_recorded_run_and_a_miss_refuses(tmp_path: Path) -> None:
    """FR-17, NFR-1: replay gives identical numbers; without recordings the arm refuses to run."""
    first = _run_all(_client(tmp_path / "rec", "record"))
    second = _run_all(_client(tmp_path / "rec", "replay"))
    assert [r.outcome.per_query for r in first] == [r.outcome.per_query for r in second]
    assert [r.outcome.metrics for r in first] == [r.outcome.metrics for r in second]
    with pytest.raises(RunRefusedError, match="recording"):
        run_enrich_arm(
            "llm", EnrichSet(items=ITEMS), _client(tmp_path / "none", "replay"), _manifest("llm"),
            seed=7, resamples=RESAMPLES,
        )  # fmt: skip


def test_llm_arms_without_a_client_are_skipped_with_a_reason() -> None:
    """FR-21: an LLM arm with no client is a skipped record, never dropped from the table."""
    data = EnrichSet(items=ITEMS)
    records = [
        run_enrich_arm(a, data, None, _manifest(a), seed=7, resamples=RESAMPLES)
        for a in ENRICH_ARM_NAMES
    ]
    assert [r.outcome.status for r in records] == ["ok", "skipped", "skipped"]
    report = build_enrich_report("EXP-020", records, seed=7, resamples=RESAMPLES)
    table = render_enrich_markdown(report, evaluate_enrich_rule(report))
    for arm in ENRICH_ARM_NAMES:
        assert f"| {arm} |" in table
    assert "arm unavailable" in table


def test_losing_llm_arms_reported_rules_stay_default(tmp_path: Path) -> None:
    """FR-21: on this tiny sample neither LLM arm meets the rule; all arms are in the table."""
    records = _run_all(_client(tmp_path / "rec", "record"))
    report = build_enrich_report("EXP-020", records, seed=7, resamples=RESAMPLES)
    decision = evaluate_enrich_rule(report)
    assert decision.meeting_rule == ()
    assert decision.proposed is None
    assert decision.default == "rules"
    assert decision.default_unchanged is True
    assert {v.arm for v in decision.verdicts} == {"llm", "hybrid"}
    table = render_enrich_markdown(report, decision)
    for arm in ENRICH_ARM_NAMES:
        assert f"| {arm} |" in table
    assert "rules stay the default" in table


def _synthetic(arm: str, role: list[float], level: list[float], usd: float) -> ArmRecord:
    ids = [f"p{i}" for i in range(len(role))]
    per = {f"role_family/{i}": v for i, v in zip(ids, role, strict=True)}
    per |= {f"seniority/{i}": v for i, v in zip(ids, level, strict=True)}
    metrics = [MetricValue(name=COST_PER_1000, value=usd, n=len(ids))]
    outcome = ArmOutcome(status="ok", metrics=metrics, per_query=per)
    return ArmRecord(run_id=f"EXP-020-{arm}", manifest=_manifest(arm)({}, {}), outcome=outcome)


def test_decision_needs_a_positive_interval_and_the_cost_ceiling() -> None:
    """FR-17: a clear win is proposed only within the cost ceiling; the cheaper winner is chosen."""
    n = 40
    base_role = [1.0 if i % 2 else 0.0 for i in range(n)]
    base_level = [1.0 if i % 3 else 0.0 for i in range(n)]
    better_level = [1.0] * n
    records = [
        _synthetic("rules", base_role, base_level, 0.0),
        _synthetic("llm", base_role, better_level, MAX_COST_USD_PER_1000 + 1.0),
        _synthetic("hybrid", base_role, better_level, MAX_COST_USD_PER_1000 / 2),
    ]
    decision = evaluate_enrich_rule(build_enrich_report("EXP-020", records, resamples=RESAMPLES))
    verdicts = {v.arm: v for v in decision.verdicts}
    assert not verdicts["llm"].meets_rule
    assert "above" in verdicts["llm"].reason
    assert verdicts["hybrid"].meets_rule
    assert decision.proposed == "hybrid"
    assert decision.default_unchanged is True
    worse_role = [min(v, 0.0) for v in base_role]
    records[2] = _synthetic("hybrid", worse_role, better_level, 0.1)
    again = evaluate_enrich_rule(build_enrich_report("EXP-020", records, resamples=RESAMPLES))
    hybrid = next(v for v in again.verdicts if v.arm == "hybrid")
    assert not hybrid.meets_rule
    assert "role_family" in hybrid.reason


def test_short_arm_asks_two_fields_cuts_the_text_and_keeps_rule_salary(tmp_path: Path) -> None:
    """EXP-024: llm-short sends 400 characters, asks two fields, keeps the rule salary."""
    from odyssean.enrich.llm_enrich import SHORT_DESCRIPTION_CHARS, build_short_prompt

    prompts: list[str] = []

    class _Short(_Inner):
        async def complete(
            self, prompt: str, *, max_output_tokens: int | None = None
        ) -> LLMResponse:
            prompts.append(prompt)
            if "tok2" in prompt:
                return LLMResponse(text='{"role_family": "bogus"}', cost_usd=CALL_COST)
            return LLMResponse(
                text='{"role_family": "ml_engineer", "seniority": "senior"}', cost_usd=CALL_COST
            )

    client = RecordingClient(
        store=RecordingStore(tmp_path / "rec"), provider="stub", model="stub-1",
        mode="record", inner=_Short(),
    )  # fmt: skip
    record = run_enrich_arm(
        "llm-short", EnrichSet(items=ITEMS), client, _manifest("llm-short"), seed=7,
        resamples=RESAMPLES,
    )  # fmt: skip
    values = _values(record)
    assert values["schema_fallbacks"] == 1  # tok2: the answer lacks seniority
    assert values["salary.all.accuracy"] == pytest.approx(1.0)  # rule salary, unchanged
    assert values["llm_calls_per_1000_postings"] == 1000.0
    assert record.manifest.prompt_hashes["enrich_classify_short"]
    assert len(prompts) == len(ITEMS)
    long_text = "x" * (SHORT_DESCRIPTION_CHARS + 50)
    assert "x" * (SHORT_DESCRIPTION_CHARS + 1) not in build_short_prompt("T", long_text)
    assert "x" * SHORT_DESCRIPTION_CHARS in build_short_prompt("T", long_text)
