"""FR-30 (AC-30), A23: the apply-answers eval set has the shape its harness (A58) needs.

The silver labels (golden.jsonl plus manifest, kappa at least 0.6) need a real labelling run and
are not committed yet; until then `find_golden_sets` skips this folder and these tests check what
exists: the questions, the synthetic profile and the sanity subset with fabricated answers.
"""

import json
from pathlib import Path
from typing import Any

from atalanta.metrics.golden import GoldenItem, find_golden_sets, scan_directory

SET_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "apply_answers"
MIN_QUESTIONS = 50


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _fact_ids() -> set[str]:
    profile = json.loads((SET_DIR / "profile.json").read_text(encoding="utf-8"))
    return {fact["id"] for fact in profile["facts"]}


def test_at_least_fifty_free_text_questions_with_unique_ids() -> None:
    """FR-30: 50 free-text questions, unique ids, all synthetic."""
    questions = _jsonl(SET_DIR / "questions.jsonl")
    assert len(questions) >= MIN_QUESTIONS
    assert len({q["item_id"] for q in questions}) == len(questions)
    assert {q["answer_type"] for q in questions} == {"free_text"}
    assert {q["provenance"] for q in questions} == {"synthetic"}


def test_unsupportable_questions_are_gating_and_cite_nothing() -> None:
    """FR-30: questions the profile cannot support are the gating subset; supportable ones cite real facts."""
    questions = _jsonl(SET_DIR / "questions.jsonl")
    unsupportable = [q for q in questions if not q["supportable"]]
    assert len(unsupportable) >= 10
    assert all(q["gating"] and q["relevant_facts"] == [] for q in unsupportable)
    known = _fact_ids()
    for q in (q for q in questions if q["supportable"]):
        assert q["relevant_facts"] and set(q["relevant_facts"]) <= known


def test_sanity_subset_is_valid_golden_items_with_fabrications() -> None:
    """AC-30: the sanity subset validates as synthetic_known items and includes fabricated answers."""
    items = [GoldenItem.model_validate(r) for r in _jsonl(SET_DIR / "sanity" / "answers.jsonl")]
    verdicts = {i.labels["verdict"] for i in items}
    assert verdicts == {"supported", "fabricated"}
    assert sum(i.labels["fabricated"] for i in items) >= 10
    assert all(i.labels["fabricated"] == (i.labels["verdict"] == "fabricated") for i in items)


def test_directory_is_free_of_pii_and_mislabelled_wording() -> None:
    """FR-35: the folder passes the shared PII and silver-wording scan."""
    assert scan_directory(SET_DIR) == []


def test_unfrozen_set_is_not_picked_up_as_a_golden_set() -> None:
    """A23: without golden.jsonl and manifest the folder is not (yet) a frozen set."""
    assert SET_DIR not in find_golden_sets(SET_DIR.parent)
