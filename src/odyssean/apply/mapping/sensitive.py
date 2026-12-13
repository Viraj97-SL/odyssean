"""Sensitive-category rules (FR-18, A32; T-43).

Right to work, sponsorship, clearance, criminal record, disability, demographics, salary
expectation, notice period and consent or declaration checkboxes are never answered by an LLM
and never inferred from the CV. A field in one of these categories is filled only from a value
the user entered as an approved user fact (still shown in the review pack for approval); without
one it stays blank and is flagged `needs_user`. Demographic questions are never defaulted to
"prefer not to say": that option is used only when the user entered it.

Categories are matched as whole phrases on the normalised label and field name. A field that
matches nothing here is simply not sensitive (this module never refuses to look).
"""

from __future__ import annotations

from typing import Final

from odyssean.apply.models import FieldPlan, FormField, UserAssertedCitation
from odyssean.apply.schema.refusal import normalise_label
from odyssean.profile.models import UserFacts

SENSITIVE_PREFIX: Final = "sensitive:"

# Order matters: more specific categories first.
CATEGORY_PHRASES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (
        "right_to_work",
        (
            "right to work",
            "authorised to work",
            "authorized to work",
            "eligible to work",
            "permission to work",
            "work authorisation",
            "work authorization",
            "work permit",
            "work eligibility",
            "visa status",
            "immigration status",
        ),
    ),
    ("sponsorship", ("sponsorship", "sponsor", "visa")),
    ("security_clearance", ("security clearance", "clearance", "bpss", "vetting")),
    (
        "criminal_record",
        ("criminal", "convicted", "conviction", "background check", "dbs", "offence", "offense"),
    ),
    (
        "disability",
        (
            "disability",
            "disabled",
            "health condition",
            "medical condition",
            "reasonable adjustment",
        ),
    ),
    ("gender", ("gender", "sex", "pronoun", "pronouns")),
    ("ethnicity", ("ethnicity", "ethnic", "race", "racial")),
    ("sexual_orientation", ("sexual orientation", "sexuality", "lgbt", "lgbtq")),
    ("religion", ("religion", "religious", "belief", "faith")),
    ("veteran_status", ("veteran", "military", "armed forces")),
    ("age", ("age", "aged", "date of birth", "birth date", "dob", "over 18")),
    (
        "salary_expectation",
        ("salary", "compensation", "expected pay", "desired pay", "pay expectation"),
    ),
    (
        "notice_period",
        (
            "notice period",
            "preferred start date",
            "desired start date",
            "earliest start",
            "when can you start",
            "available from",
            "availability",
        ),
    ),
)
_CONSENT_PHRASES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (
        "accuracy_declaration",
        ("declare", "declaration", "certify", "true and correct", "information is accurate"),
    ),
    (
        "data_processing_consent",
        (
            "consent",
            "privacy",
            "gdpr",
            "data protection",
            "personal data",
            "data being stored",
            "terms and conditions",
        ),
    ),
)
_CONSENT_KINDS: Final = frozenset({"checkbox", "radio"})
_TRUE_VALUES: Final = frozenset(
    {"yes", "true", "agree", "agreed", "checked", "i agree", "i consent"}
)


def _has_phrase(text: str, phrases: tuple[str, ...]) -> bool:
    padded = f" {text} "
    return any(f" {phrase} " in padded for phrase in phrases)


def classify_sensitive(field: FormField) -> str | None:
    """The sensitive category of a field, or None when it is not one of the FR-18 categories."""
    text = normalise_label(f"{field.label} {field.field_id}")
    for category, phrases in CATEGORY_PHRASES:
        if _has_phrase(text, phrases):
            return category
    is_choice = field.kind in _CONSENT_KINDS
    for category, phrases in _CONSENT_PHRASES:
        if _has_phrase(text, phrases) and (is_choice or "consent" in text or "declar" in text):
            return category
    return None


def llm_allowed(field: FormField) -> bool:
    """False for every sensitive category: no LLM may propose these answers."""
    return classify_sensitive(field) is None


def _resolve_value(field: FormField, fact: str) -> str | None:
    """The value to type for `fact`, or None when it does not fit the field's choices."""
    if field.kind == "checkbox":
        return "true" if fact.strip().casefold() in _TRUE_VALUES else None
    if field.options:
        wanted = fact.strip().casefold()
        return next((o for o in field.options if o.strip().casefold() == wanted), None)
    return fact.strip() or None


def _blank(field: FormField, category: str, reason: str) -> FieldPlan:
    return FieldPlan(
        field_id=field.field_id,
        status="needs_user",
        origin="user_input",
        rule_id=f"{SENSITIVE_PREFIX}{category}",
        reason=reason,
    )


def plan_sensitive_field(field: FormField, user_facts: UserFacts) -> FieldPlan | None:
    """Plan a sensitive field from approved user facts only; None when it is not sensitive."""
    category = classify_sensitive(field)
    if category is None:
        return None
    fact: str | None = getattr(user_facts, category, None)
    if fact is None or not fact.strip():
        return _blank(field, category, f"{category}: no user fact entered; left blank")
    value = _resolve_value(field, fact)
    if value is None:
        return _blank(field, category, f"{category}: user fact does not match the field's choices")
    return FieldPlan(
        field_id=field.field_id,
        status="ready",
        value=value,
        origin="user_fact",
        rule_id=f"{SENSITIVE_PREFIX}{category}",
        confidence=1.0,
        citations=[UserAssertedCitation(fact_id=category)],
    )
