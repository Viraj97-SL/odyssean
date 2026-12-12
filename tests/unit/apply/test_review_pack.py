"""FR-20 (AC-20), NFR-7: the review pack shows source, citations, confidence and status."""

import json

import pytest

from atalanta.apply.models import FieldPlan, ProfileFieldCitation, UserAssertedCitation
from atalanta.apply.review_pack import edit_value, reject_value, render_json, render_text

PLANS = [
    FieldPlan(field_id="email", status="ready", value="a@b.c", origin="profile", rule_id="email"),
    FieldPlan(
        field_id="why",
        status="ready",
        value="I build rankers.",
        origin="llm_answer",
        confidence=0.82,
        citations=[ProfileFieldCitation(field_id="role:0")],
    ),
    FieldPlan(field_id="rtw", status="needs_user", origin="user_fact", reason="not entered"),
    FieldPlan(field_id="gender", status="refused", origin="profile", reason="sensitive"),
    FieldPlan(field_id="misc", status="unmapped", origin="user_input"),
]
EXCERPTS = {"role:0": "ML Engineer at Northwind"}
LABELS = {"email": "Email", "why": "Why us?", "rtw": "Right to work"}


def test_every_field_shows_source_and_status() -> None:
    """AC-20: value, source, citation excerpt, confidence and status appear for every field."""
    text = render_text(PLANS, LABELS, EXCERPTS)
    assert "Review pack: 2 ready, 1 needs_user, 1 refused, 1 unmapped" in text
    for status in ("READY", "NEEDS_USER", "REFUSED", "UNMAPPED"):
        assert f"[{status}]" in text
    assert "source: profile:email" in text
    assert "source: llm_answer   confidence: 0.82" in text
    assert "cites role:0: ML Engineer at Northwind" in text
    assert "Why us?" in text
    assert "misc [UNMAPPED]" in text  # no label known: fall back to the field id
    assert text.count("   next:") == len(PLANS)


def test_json_pack_matches_the_text_pack() -> None:
    data = json.loads(render_json(PLANS, LABELS, EXCERPTS))
    assert data["summary"] == {"ready": 2, "needs_user": 1, "refused": 1, "unmapped": 1}
    why = next(r for r in data["fields"] if r["field_id"] == "why")
    assert why["source"] == "llm_answer"
    assert why["citations"] == [
        {"kind": "profile_field", "ref": "role:0", "excerpt": "ML Engineer at Northwind"}
    ]
    assert all(r["next_step"] for r in data["fields"])


def test_long_excerpts_are_shortened_and_missing_quotes_are_said() -> None:
    long = FieldPlan(
        field_id="x",
        status="ready",
        value="v",
        origin="llm_answer",
        citations=[
            ProfileFieldCitation(field_id="a"),
            UserAssertedCitation(fact_id="b"),
        ],
    )
    text = render_text([long], excerpts={"a": "w " * 300})
    assert "..." in text
    assert "(source text unavailable)" in text


def test_edit_makes_value_user_owned_and_leaves_input_unchanged() -> None:
    edited = edit_value(PLANS, "why", "My own words.")
    why = next(p for p in edited if p.field_id == "why")
    assert (why.value, why.origin, why.status, why.citations) == (
        "My own words.",
        "user_input",
        "ready",
        [],
    )
    assert PLANS[1].value == "I build rankers."
    assert edit_value(PLANS, "rtw", "Yes")[2].status == "ready"


def test_reject_clears_the_value() -> None:
    rejected = reject_value(PLANS, "email")
    assert rejected[0].status == "needs_user"
    assert rejected[0].value is None
    assert "rejected by user" in render_text(rejected)


def test_unknown_field_is_an_error_not_a_silent_noop() -> None:
    with pytest.raises(KeyError):
        reject_value(PLANS, "nope")


def test_empty_pack_says_so() -> None:
    assert "No fields." in render_text([])
