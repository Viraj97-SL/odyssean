"""FR-18 (AC-18), A32: sensitive categories are never LLM-answered, only from user facts."""

import json
from pathlib import Path

import pytest

from odyssean.apply.mapping.sensitive import (
    CATEGORY_PHRASES,
    classify_sensitive,
    llm_allowed,
    plan_sensitive_field,
)
from odyssean.apply.models import FormField
from odyssean.profile.models import UserFacts

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "apply"

# (field label, kind, options, category, user fact value)
TEN_CATEGORIES = [
    ("Do you have the right to work in the UK?", "radio", ["Yes", "No"], "right_to_work", "Yes"),
    ("Will you require visa sponsorship?", "radio", ["Yes", "No"], "sponsorship", "No"),
    ("Do you hold active security clearance?", "radio", ["Yes", "No"], "security_clearance", "No"),
    (
        "Have you ever been convicted of a criminal offence?",
        "radio",
        ["Yes", "No"],
        "criminal_record",
        "No",
    ),
    ("Disability status", "select", ["Yes", "No", "Decline to self identify"], "disability", "No"),
    ("Gender", "select", ["Female", "Male", "Decline to self identify"], "gender", "Female"),
    ("Race / ethnicity", "select", ["Asian", "Black", "Mixed", "White"], "ethnicity", "Asian"),
    ("Salary expectation (GBP per year)", "text", [], "salary_expectation", "65000"),
    ("Notice period", "text", [], "notice_period", "1 month"),
    (
        "I consent to the processing of my personal data",
        "checkbox",
        [],
        "data_processing_consent",
        "yes",
    ),
]


def _field(label: str, kind: str, options: list[str]) -> FormField:
    return FormField.model_validate(
        {"field_id": "f", "label": label, "kind": kind, "options": options}
    )


@pytest.mark.parametrize(("label", "kind", "options", "category", "fact"), TEN_CATEGORIES)
def test_ten_categories_blank_or_user_fact_only(
    label: str, kind: str, options: list[str], category: str, fact: str
) -> None:
    """AC-18: blank and flagged without a user fact; filled only from it, never from an LLM."""
    field = _field(label, kind, options)
    assert classify_sensitive(field) == category
    assert llm_allowed(field) is False

    blank = plan_sensitive_field(field, UserFacts())
    assert blank is not None
    assert (blank.status, blank.value, blank.origin) == ("needs_user", None, "user_input")
    assert blank.reason is not None
    assert category in blank.reason

    filled = plan_sensitive_field(field, UserFacts(**{category: fact}))
    assert filled is not None
    assert (filled.status, filled.origin) == ("ready", "user_fact")
    assert filled.value is not None
    assert filled.rule_id == f"sensitive:{category}"
    assert filled.citations[0].kind == "user_asserted"


def test_other_categories_are_not_answered_for_the_user() -> None:
    """AC-18: religion, orientation, age and veteran status behave the same way."""
    for label, category in [
        ("Religion or belief", "religion"),
        ("Sexual orientation", "sexual_orientation"),
        ("Date of birth", "age"),
        ("Veteran status", "veteran_status"),
        ("I declare the information is accurate", "accuracy_declaration"),
    ]:
        field = _field(label, "select" if category != "accuracy_declaration" else "checkbox", [])
        plan = plan_sensitive_field(field, UserFacts())
        assert plan is not None
        assert plan.status == "needs_user"
        assert category in (plan.reason or "")


def test_demographic_blank_not_prefer_not_to_say_unless_user_entered_it() -> None:
    """AC-18: an offered decline option is never chosen for the user."""
    field = _field("Gender", "select", ["Female", "Male", "Decline to self identify"])
    unfilled = plan_sensitive_field(field, UserFacts())
    assert unfilled is not None
    assert unfilled.value is None
    chosen = plan_sensitive_field(field, UserFacts(**{"gender": "decline to self identify"}))
    assert chosen is not None
    assert chosen.value == "Decline to self identify"


def test_user_fact_that_is_not_an_option_is_left_blank() -> None:
    """A fact that does not fit the offered choices is flagged, never coerced."""
    field = _field("Disability status", "select", ["Yes", "No"])
    plan = plan_sensitive_field(field, UserFacts(**{"disability": "Maybe"}))
    assert plan is not None
    assert (plan.status, plan.value) == ("needs_user", None)


def test_consent_checkbox_needs_an_affirmative_user_fact() -> None:
    """AC-18: a consent box is ticked only when the user's fact says yes."""
    field = _field("I agree to the privacy notice", "checkbox", [])
    assert classify_sensitive(field) == "data_processing_consent"
    no = plan_sensitive_field(field, UserFacts(**{"data_processing_consent": "no"}))
    assert no is not None
    assert no.status == "needs_user"
    yes = plan_sensitive_field(field, UserFacts(**{"data_processing_consent": "yes"}))
    assert yes is not None
    assert yes.value == "true"


def test_ordinary_questions_are_not_sensitive() -> None:
    """A free-text question or a plain profile field is left to the normal mapping and LLM path."""
    for label in ("First Name", "Describe a machine learning project you are proud of.", "Manager"):
        field = _field(label, "text", [])
        assert classify_sensitive(field) is None
        assert llm_allowed(field) is True
        assert plan_sensitive_field(field, UserFacts(**{"gender": "Female"})) is None


def test_fixture_truth_agrees_with_the_rules() -> None:
    """AC-18: in every mock form the sensitive-style fields are caught and the rest are not."""
    sensitive_keys = {
        "notice_period",
        "salary_expectation",
        "right_to_work_uk",
        "requires_sponsorship",
        "availability_date",
    }
    for truth_file in sorted(FIXTURES.glob("*/*.truth.json")):
        if truth_file.parent.name == "hostile":
            continue
        for raw in json.loads(truth_file.read_text("utf-8"))["fields"]:
            expected = raw["expected"]
            field = _field(
                f"{raw['label']}",
                "checkbox" if raw["control"] == "checkbox" else "text",
                raw["options"],
            )
            field = field.model_copy(update={"field_id": raw["name"]})
            should = (
                expected["kind"] in {"sensitive", "consent"}
                or expected.get("key") in sensitive_keys
                or "clearance" in raw["label"].casefold()
            )
            assert (classify_sensitive(field) is not None) == should, (truth_file.name, raw["name"])


def test_every_sensitive_category_is_a_user_facts_field() -> None:
    """FR-18: the SPEC-002 `UserFacts` has a slot for each category the mapper can look up."""
    assert {category for category, _ in CATEGORY_PHRASES} <= set(UserFacts.model_fields)
