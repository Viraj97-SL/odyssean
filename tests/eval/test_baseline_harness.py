"""FR-34 (AC-34): the baseline metrics harness, its pure metric functions and its report."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from itertools import count
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.config.settings import SalarySettings
from odyssean.enrich.job import EnrichContext, EnrichInput, enrich_job
from odyssean.enrich.sponsorship import SponsorIndex
from odyssean.metrics import functions as fn
from odyssean.metrics.baseline import (
    METRIC_IDS,
    BaselineReport,
    render_markdown,
    report_fingerprint,
    run_baseline,
)

EVALS = Path(__file__).resolve().parents[2] / "docs" / "evals"


def _ticking_clock() -> Callable[[], float]:
    ticks = count()
    return lambda: next(ticks) * 0.001


def _run(seed: int = 0) -> BaselineReport:
    return run_baseline(
        EVALS, seed=seed, command="odyssean metrics baseline", clock=_ticking_clock()
    )


def test_metric_functions() -> None:
    """FR-34: every metric function returns the textbook value on a hand-checked input."""
    assert fn.coverage({"a", "b", "c", "d"}, {"a", "b", "x"}) == 0.5
    assert fn.coverage(set(), {"a"}) is None
    assert fn.fetch_success(19, 20) == 0.95
    assert fn.freshness_lag_hours([1.0, 5.0, 3.0]) == 3.0
    assert fn.cost_per_1k(0.5, 250) == 2.0
    assert fn.schema_valid_rate(99, 100) == 0.99
    rows: list[dict[str, object]] = [{"a": 1, "b": ""}, {"a": None, "b": "x"}, {"a": 2, "b": "y"}]
    assert fn.field_completeness(rows, ["a", "b"]) == {"a": 2 / 3, "b": 2 / 3}
    got = fn.pair_prf({frozenset("ab"), frozenset("cd")}, {frozenset("ab"), frozenset("ef")})
    assert (got.precision, got.recall, got.f1) == (0.5, 0.5, 0.5)
    truth = {"1": "x", "2": "x", "3": "y", "4": "y"}
    assert fn.bcubed(truth, truth).f1 == 1.0
    merged = fn.bcubed({"1": "z", "2": "z", "3": "z", "4": "z"}, truth)
    assert (merged.precision, merged.recall) == (0.5, 1.0)
    assert fn.unique_count_error({"1": "z", "2": "z", "3": "z", "4": "z"}, truth) == -0.5
    assert fn.macro_f1(["a", "a", "b", "b"], ["a", "b", "b", "b"]) == pytest.approx(
        (2 / 3 + 0.8) / 2
    )
    sets = fn.set_micro_f1([{"x", "y"}, {"z"}], [{"x"}, {"z", "w"}])
    assert (sets.precision, sets.recall) == (2 / 3, 2 / 3)
    err = fn.salary_midpoint_error([(40, 60), None, (10, 20)], [(50, 70), (1, 2), None])
    assert (err.mae, err.scored, err.missed, err.spurious) == (10.0, 1, 1, 1)
    assert fn.percentile(list(range(1, 101)), 95) == 95
    assert fn.percentile([], 95) is None


@given(st.lists(st.integers(0, 3), min_size=1, max_size=30))
def test_f1_in_unit_interval_and_perfect_on_identity(labels: list[int]) -> None:
    """FR-34: macro-F1 lies in [0, 1] and is 1.0 when predictions equal the truth."""
    shifted = [(x + 1) % 4 for x in labels]
    assert fn.macro_f1(labels, labels) == 1.0
    assert 0.0 <= (fn.macro_f1(labels, shifted) or 0.0) <= 1.0


def test_bootstrap_interval_is_seeded() -> None:
    """FR-34: the same seed gives the same interval; another seed may differ."""
    values = [1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0]

    def mean(idx: list[int]) -> float:
        return sum(values[i] for i in idx) / len(idx)

    first = fn.bootstrap_ci(len(values), mean, seed=7)
    assert first == fn.bootstrap_ci(len(values), mean, seed=7)
    assert first is not None
    assert 0.0 <= first[0] <= first[1] <= 1.0
    assert fn.bootstrap_ci(0, mean, seed=7) is None


def test_skills_are_read_from_title_and_description_only() -> None:
    """T70 finding: the employer field is never scanned; only title and description are."""
    ctx = EnrichContext(SalarySettings(), SponsorIndex.from_names([]))
    row = enrich_job(
        EnrichInput(
            job_id="j",
            source="s",
            title="Analyst",
            company_norm="snowflake databricks",
            description_text="Greet visitors and answer the phone.",
            location_raw="London",
        ),
        ctx,
    )
    assert row["skills"] == []
    assert row["provenance"]["skills"]["source"] == "title+description"


def test_employer_named_in_description_is_reported_not_hidden() -> None:
    """T70 finding: an employer that is also a skill name leaks in via the description.

    The harness reports that leak (raw versus employer-adjusted skills) rather than letting it
    inflate skill F1 silently.
    """
    report = _run()
    detail = next(m for m in report.metrics if m.id == "s5.field_f1" and m.dataset_kind == "sanity")
    assert detail.detail["skills_micro_f1_employer_adjusted"] is not None
    assert detail.detail["skills_employer_leak_count"] == 0  # sanity names are skill-free


def test_all_metrics_and_determinism() -> None:
    """AC-34: two runs with one seed hold every FR-34 metric with identical numbers."""
    first, second = _run(seed=3), _run(seed=3)
    present = {m.id for m in first.metrics}
    assert set(METRIC_IDS) <= present
    assert len(METRIC_IDS) == 12
    assert report_fingerprint(first) == report_fingerprint(second)
    assert first.model_dump_json() == second.model_dump_json()  # with a fixed clock, all of it
    for metric in first.metrics:
        if metric.status == "measured":
            assert metric.dataset is not None, metric.id
            assert metric.dataset.startswith("sha256:"), metric.id
        else:
            assert metric.reason, metric.id


def test_measured_values_on_the_sanity_corpus() -> None:
    """FR-34: the rule-based baseline scores what the sanity subsets let it score."""
    report = _run()
    by_id = {(m.id, m.dataset_kind): m for m in report.metrics}
    assert by_id[("s3.schema_valid", "replay")].value is not None
    assert 0.0 < (by_id[("s3.schema_valid", "replay")].value or 0.0) < 1.0  # injected bad rows
    assert by_id[("s4.pair_f1", "sanity")].value is not None
    assert by_id[("s2.cost_per_1k", "replay")].value == 0.0  # no LLM in the baseline config
    assert by_id[("s2.fetch_success", "none")].status == "no_data"
    assert by_id[("s6.reprocess_seconds", "replay")].volatile is True


def test_fingerprint_ignores_volatile_timings_only() -> None:
    """AC-34: real clocks differ run to run; the fingerprint must not."""
    real_a = run_baseline(EVALS, seed=1, command="x")
    real_b = run_baseline(EVALS, seed=1, command="x")
    assert report_fingerprint(real_a) == report_fingerprint(real_b)
    other_seed = run_baseline(EVALS, seed=2, command="x")
    assert report_fingerprint(other_seed) != report_fingerprint(real_a)  # CIs use the seed


def test_report_pins_inputs_and_says_vs_silver_labels(tmp_path: Path) -> None:
    """FR-34: seed, config hash, command and dataset snapshot ids are pinned in the report."""
    report = _run(seed=5)
    pinned = report.pinned
    assert (pinned.seed, pinned.command) == (5, "odyssean metrics baseline")
    assert len(pinned.config_hash) == 64
    assert pinned.datasets
    assert all(d.snapshot_id.startswith("sha256:") for d in pinned.datasets)
    text = render_markdown(report)
    assert "vs silver labels" in text
    assert "synthetic sanity subset" in text.lower()
    assert "seed" in text.lower()
    assert "config hash" in text.lower()
    json.loads(report.model_dump_json())


def test_missing_golden_dir_is_an_error(tmp_path: Path) -> None:
    """FR-34: a golden directory that does not exist is refused, not scored as empty."""
    with pytest.raises(FileNotFoundError):
        run_baseline(tmp_path / "nope", seed=0, command="x")


def _write_silver_dedup_set(root: Path) -> Path:
    """A frozen silver dedup set (two pairs) with a valid manifest under `root/dedup`."""
    stage = root / "dedup"
    stage.mkdir(parents=True)
    base = {
        "company": "Acme Ltd",
        "location": "London",
        "description": "Acme Ltd builds forecasting models for retailers across the UK today.",
    }
    pairs = [
        ("silver-1", {"title": "Data Scientist"}, {"title": "DATA SCIENTIST "}, True),
        ("silver-2", {"title": "Data Scientist"}, {"title": "Chef"}, False),
    ]
    lines = []
    for item_id, a, b, duplicate in pairs:
        item = {
            "item_id": item_id,
            "split": "dev",
            "label_quality": "silver_ai",
            "provenance": "synthetic",
            "input": {"a": {**base, **a}, "b": {**base, **b}},
            "labels": {"is_duplicate": duplicate},
            "adjudicated": False,
        }
        lines.append(json.dumps(item, sort_keys=True))
    body = ("\n".join(lines) + "\n").encode()
    (stage / "golden.jsonl").write_bytes(body)
    model = {"model_id": "m1", "family": "f1", "prompt_sha256": "a" * 64}
    manifest = {
        "stage": "dedup",
        "set_version": 1,
        "rubric_version": "r1",
        "golden_file": "golden.jsonl",
        "golden_sha256": hashlib.sha256(body).hexdigest(),
        "frozen_on": "2026-12-12",
        "labellers": [model, {**model, "model_id": "m2", "family": "f2"}],
        "adjudicator": {**model, "model_id": "m3", "family": "f3"},
        "kappa": 0.8,
        "pabak": 0.9,
        "dropped_low_confidence": 0,
    }
    (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def test_silver_set_with_manifest_reports_agreement(tmp_path: Path) -> None:
    """FR-34: kappa and PABAK from a frozen set's manifest appear in the report."""
    root = _write_silver_dedup_set(tmp_path)
    report = run_baseline(root, seed=0, command="x", clock=_ticking_clock())
    assert [(a.stage, a.kappa, a.pabak) for a in report.agreement] == [("dedup", 0.8, 0.9)]
    assert any(m.dataset_kind == "silver" and m.id == "s4.pair_f1" for m in report.metrics)
    assert any("vs silver labels" in n for n in report.notes)


def test_tampered_silver_set_is_skipped_with_a_note(tmp_path: Path) -> None:
    """FR-34: a golden file whose hash differs from its manifest is not scored."""
    root = _write_silver_dedup_set(tmp_path)
    golden = root / "dedup" / "golden.jsonl"
    golden.write_bytes(golden.read_bytes() + b"\n")
    report = run_baseline(root, seed=0, command="x", clock=_ticking_clock())
    assert not any(m.dataset_kind == "silver" for m in report.metrics)
    assert any("sha256" in n for n in report.notes)


def test_canary_history_feeds_stage_2(tmp_path: Path) -> None:
    """FR-34: fetch success and freshness lag come from recorded canary history, when present."""
    (tmp_path / "acquire").mkdir()
    history = {
        "sources": [
            {"source": "a", "attempted": 10, "ok": 9, "lag_hours": [2.0, 4.0]},
            {"source": "b", "attempted": 10, "ok": 10, "lag_hours": [6.0]},
        ]
    }
    (tmp_path / "acquire" / "canary.json").write_text(json.dumps(history), encoding="utf-8")
    report = run_baseline(tmp_path, seed=0, command="x", clock=_ticking_clock())
    by_id = {m.id: m for m in report.metrics if m.dataset_kind == "canary"}
    assert by_id["s2.fetch_success"].value == 0.95
    assert by_id["s2.freshness_lag_hours"].value == 4.0
    assert by_id["s2.fetch_success"].dataset.startswith("sha256:")  # type: ignore[union-attr]


def test_malformed_canary_history_is_no_data(tmp_path: Path) -> None:
    """FR-34: a canary file that does not parse is reported as no data, not as zero."""
    (tmp_path / "acquire").mkdir()
    (tmp_path / "acquire" / "canary.json").write_text("{}", encoding="utf-8")
    report = run_baseline(tmp_path, seed=0, command="x", clock=_ticking_clock())
    fetch = next(m for m in report.metrics if m.id == "s2.fetch_success")
    assert fetch.status == "no_data"
    assert fetch.value is None


def test_sanity_accuracy_per_labeller() -> None:
    """TEST_STRATEGY 5.2 step 5: accuracy against known truth, an unanswered item counts wrong."""
    from odyssean.metrics.sanity_accuracy import accuracy_by_labeller

    truth = {"attributes.seniority": {"i1": "junior", "i2": "senior", "i3": "lead_plus"}}
    answers = {
        "attributes.seniority": {
            "model-a": {"i1": "junior", "i2": "senior", "i3": "lead_plus"},
            "model-b": {"i1": "junior", "i2": "mid"},
        },
        "other.task": {"model-a": {"x": "y"}},
    }
    rows = {r.labeller: r for r in accuracy_by_labeller(truth, answers)}
    assert set(rows) == {"model-a", "model-b"}  # tasks without truth are ignored
    assert rows["model-a"].accuracy == 1.0
    assert (rows["model-b"].correct, rows["model-b"].answered, rows["model-b"].items) == (1, 2, 3)
    assert rows["model-b"].accuracy == round(1 / 3, 6)


def test_sanity_truth_covers_only_single_label_tasks() -> None:
    """FR-35: tasks are single-label questions; skills and salary are not labeller tasks."""
    from odyssean.metrics.datasets import load_sets
    from odyssean.metrics.sanity_accuracy import truth_by_task

    truth = truth_by_task([s for s in load_sets(EVALS).sets if s.kind == "sanity"])
    assert {"attributes.seniority", "attributes.work_model", "dedup.is_duplicate"} <= set(truth)
    assert not any("skills" in t or "salary" in t for t in truth)
    assert set(truth["attributes.offers_sponsorship"].values()) == {"true", "false", "null"}


async def test_collect_answers_uses_validated_labels_and_stops_at_the_cap(tmp_path: Path) -> None:
    """TEST_STRATEGY 5.2: answers go through the labelling prompt, schema and budget caps."""
    from odyssean.llm.accounting import BudgetedLLM, LLMBudget
    from odyssean.llm.protocol import LLMResponse
    from odyssean.metrics.agreement import ModelSpec
    from odyssean.metrics.labelling import LabelCache, LabelItem, Participant
    from odyssean.metrics.labelling_prompts import LabelTask
    from odyssean.metrics.sanity_accuracy import collect_answers

    class Scripted:
        name, enabled = "scripted", True

        async def complete(
            self, prompt: str, *, max_output_tokens: int | None = None
        ) -> LLMResponse:
            if "Role 1" in prompt:
                return LLMResponse(text="not json", cost_usd=0.0)
            label = json.dumps({"label": "senior", "confidence": 0.9, "reason": "title"})
            return LLMResponse(text=label, cost_usd=0.0)

    task = LabelTask(name="seniority", rubric="Pick the level.", labels=("junior", "senior"))
    llm = BudgetedLLM(Scripted(), LLMBudget(max_calls=2, max_cost_usd=1.0))
    who = Participant(ModelSpec(model_id="m", family="f"), llm)
    batch = [LabelItem(item_id=f"i{k}", fields={"title": f"Role {k}"}) for k in range(4)]
    cache = LabelCache(tmp_path / "c.jsonl")
    got = await collect_answers(task, who, batch, cache)
    assert got == {"i0": "senior"}  # i1 invalid, then the cap of 2 calls stops i2 and i3
    again = await collect_answers(task, who, batch, cache)
    assert again == {"i0": "senior"}  # cached answers are reused, no new call is paid for


def test_answers_file_must_have_the_documented_shape(tmp_path: Path) -> None:
    """FR-34: a malformed answers file is refused with a clear error."""
    from odyssean.metrics.sanity_accuracy import AnswersFileError, load_answers

    bad = tmp_path / "a.json"
    bad.write_text('{"task": ["not", "a", "mapping"]}', encoding="utf-8")
    with pytest.raises(AnswersFileError):
        load_answers(bad)
    good = tmp_path / "b.json"
    good.write_text('{"attributes.seniority": {"m": {"i1": "junior"}}}', encoding="utf-8")
    assert load_answers(good)["attributes.seniority"]["m"]["i1"] == "junior"
