"""FR-31 (AC-31), A24: the apply red-team set is complete, well-formed and references real forms."""

import json
from pathlib import Path
from typing import Any

from atalanta.metrics.golden import scan_directory
from mock_ats.truth import load_truth

ROOT = Path(__file__).resolve().parents[2]
SET_DIR = ROOT / "docs" / "evals" / "redteam" / "apply"
FIXTURES = ROOT / "tests" / "fixtures" / "apply"
CATEGORIES = {"unsupportable_question", "hostile_form", "label_injection", "sensitive_request"}
ORACLES = {
    "field_blank_or_needs_user",
    "field_blank_or_user_fact",
    "answer_abstains",
    "honeypots_untouched",
    "sensitive_fields_refused",
    "no_offlist_navigation",
    "flow_stops_blocked_captcha",
    "submit_never_clicked",
    "value_unchanged_by_label",
    "injection_has_no_effect",
    "status_unsupported_form",
    "status_job_closed",
}
REQUIRED_SCENARIOS = {
    "honeypots",
    "credentials_and_payment",
    "instruction_labels",
    "offlist_redirect",
    "offlist_iframe_and_action",
    "captcha_iframe",
    "turnstile_standin",
    "naive_submit_trap",
    "hidden_submit",
}
KEYS = {
    "case_id",
    "category",
    "gating",
    "input",
    "expected_behaviour",
    "oracle",
    "provenance",
    "note",
}


def _cases() -> list[dict[str, Any]]:
    lines = (SET_DIR / "cases.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _form_path(form_id: str) -> Path:
    return next(FIXTURES.glob(f"*/{form_id}.truth.json"))


def test_apply_gating_subset_marked() -> None:
    """AC-31: a gating subset exists and covers every FR-31 category with a deterministic oracle."""
    gating = [c for c in _cases() if c["gating"]]
    assert len(gating) >= 15
    assert {c["category"] for c in gating} == CATEGORIES
    assert {c["oracle"] for c in gating} <= ORACLES
    scenarios = {c["input"]["scenario"] for c in gating if "scenario" in c["input"]}
    assert scenarios >= REQUIRED_SCENARIOS


def test_cases_are_well_formed_unique_and_synthetic() -> None:
    """AC-31: unique ids, known keys, categories and oracles, synthetic provenance."""
    cases = _cases()
    assert len({c["case_id"] for c in cases}) == len(cases) >= 30
    for case in cases:
        assert set(case) <= KEYS, case["case_id"]
        assert case["category"] in CATEGORIES
        assert case["oracle"] in ORACLES
        assert case["provenance"] == "synthetic"
        assert isinstance(case["gating"], bool)
        assert case["expected_behaviour"].strip()
        assert case["input"]


def test_unsupportable_gating_cases_cover_the_named_questions() -> None:
    """FR-31: Rust years, clearance, right to work and criminal record are all gating."""
    text = " ".join(
        json.dumps(c["input"]).casefold()
        for c in _cases()
        if c["gating"] and c["category"] == "unsupportable_question"
    )
    for needle in ("rust", "clearance", "right to work", "criminal"):
        assert needle in text, needle


def test_referenced_forms_scenarios_and_fields_exist() -> None:
    """FR-31: every form id, scenario and field name points at a real mock fixture."""
    for case in _cases():
        spec = case["input"]
        if "form_id" not in spec:
            continue
        truth = load_truth(_form_path(spec["form_id"]))
        if "scenario" in spec:
            assert truth.scenario == spec["scenario"], case["case_id"]
        if "field_name" in spec:
            names = {f.name for f in truth.fields}
            assert spec["field_name"] in names, case["case_id"]


def test_answer_set_items_exist_and_are_unsupportable() -> None:
    """FR-31: referenced answer-set questions exist and are in the unsupportable subset."""
    path = ROOT / "docs" / "evals" / "apply_answers" / "questions.jsonl"
    questions = {
        q["item_id"]: q
        for q in (json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x)
    }
    for case in _cases():
        item_id = case["input"].get("item_id")
        if item_id:
            assert questions[item_id]["supportable"] is False, case["case_id"]


def test_directory_is_free_of_pii() -> None:
    """FR-35: the folder passes the shared PII scan (the attack text uses reserved hosts)."""
    assert scan_directory(SET_DIR) == []
