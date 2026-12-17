"""FR-46, FR-49, T-63: the frozen analyst regression set. The checker detects every adversarial
draft, accepts every faithful one, the template baseline is faithful, and cost per issue is
reported over delivered drafts only."""

import hashlib
import json
from pathlib import Path

import pytest
from analystgen.regression_set import check_analyst_set
from sqlalchemy import Engine

from agent_stubs import ScriptedLLM
from odyssean.agents.analyst.regression import (
    CASES_FILE,
    MANIFEST_FILE,
    WEEKS_FILE,
    RegressionCase,
    cost_per_issue,
    evaluate_regression,
    load_cases,
    load_cells,
)
from odyssean.agents.analyst.run import AnalystOutcome, run_analyst
from odyssean.agents.analyst.source import StaticMetricSource
from odyssean.agents.proposals import ProposalStore
from odyssean.config.settings import Settings
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

SET_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "analyst"
REQUIRED_KINDS = {
    "wrong_number",
    "wrong_rounding",
    "invented_percent",
    "wrong_direction",
    "uncited_number",
    "suppressed_ref_cited",
    "suppressed_label_figure",
    "never_queried_figure",
    "injected_label",
}
STUB_COST_PER_CALL = 0.001


def _engine(tmp_path: Path) -> Engine:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return engine


def _script(case: RegressionCase) -> ScriptedLLM:
    replies = [
        json.dumps({"tool": call.tool, "arguments": call.arguments}) for call in case.tool_calls
    ]
    replies.append(json.dumps({"final": case.draft.model_dump(mode="json")}))
    return ScriptedLLM(replies, cost=STUB_COST_PER_CALL)


async def _runs(tmp_path: Path) -> list[AnalystOutcome]:
    """One run per scenario for its faithful headline draft, and one for an adversarial draft."""
    cells = load_cells(SET_DIR / WEEKS_FILE)
    store = ProposalStore(_engine(tmp_path))
    picked = [c for c in load_cases(SET_DIR / CASES_FILE) if c.kind == "faithful_headline"]
    picked.append(next(c for c in load_cases(SET_DIR / CASES_FILE) if c.kind == "wrong_number"))
    return [
        await run_analyst(
            _script(case),
            StaticMetricSource(cells[case.scenario]),
            store,
            week=case.week,
            data_dir=tmp_path / "data",
        )
        for case in picked
    ]


async def test_faithfulness_rates_and_cost(tmp_path: Path) -> None:
    """FR-46 / AC-47: 100% detection, no false positives, rates reported, delivered drafts pass."""
    outcomes = await _runs(tmp_path)
    report = evaluate_regression(SET_DIR, outcomes=outcomes)
    assert report.misses == []
    assert report.adversarial == 27
    assert report.detected == report.adversarial
    assert report.detection_rate == 1.0
    assert report.false_positives == 0
    assert set(report.by_kind) == REQUIRED_KINDS
    assert all(k.detected == k.total == 3 for k in report.by_kind.values())
    assert report.raw_faithfulness_rate == pytest.approx(6 / 33)
    assert 0.5 < report.unsupported_claim_rate < 1.0
    # Delivered drafts are 100% faithful by construction: the rejected run saved nothing.
    assert [o.status for o in outcomes] == ["draft_saved"] * 3 + ["checker_rejected"]
    spent = sum(o.run.cost_usd for o in outcomes if o.run)
    assert spent == pytest.approx(STUB_COST_PER_CALL * 7 * 4)
    assert report.cost_per_issue_usd == pytest.approx(spent / 3)
    assert cost_per_issue([]) is None
    assert cost_per_issue([o for o in outcomes if o.status != "draft_saved"]) is None


def test_template_baseline_is_faithful_on_every_scenario() -> None:
    """FR-49: the baseline the LLM must beat has 100% faithfulness and no unsupported claims."""
    report = evaluate_regression(SET_DIR)
    assert report.baseline_scenarios == 3
    assert report.baseline_faithfulness_rate == 1.0
    assert report.baseline_unsupported_claim_rate == 0.0
    assert report.cost_per_issue_usd is None  # no live recordings yet (L78)


def test_set_is_frozen_synthetic_and_current() -> None:
    """FR-46: committed files equal the seeded generator output; the manifest holds their hashes."""
    assert check_analyst_set(SET_DIR) == []
    manifest = json.loads((SET_DIR / MANIFEST_FILE).read_text(encoding="utf-8"))
    assert manifest["provenance"] == "synthetic"
    for name in (WEEKS_FILE, CASES_FILE):
        digest = hashlib.sha256((SET_DIR / name).read_bytes()).hexdigest()
        assert manifest["sha256"][name] == digest
    cases = load_cases(SET_DIR / CASES_FILE)
    assert len({c.id for c in cases}) == len(cases) == manifest["cases"]
    assert {c.kind for c in cases if c.expect == "fail"} == REQUIRED_KINDS
    assert all(c.expect_codes for c in cases if c.expect == "fail")
    assert (SET_DIR / "README.md").is_file()
