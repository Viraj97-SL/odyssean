"""FR-15 (AC-15), A28: honeypot and sensitive fields are refused with a reason (pure tests)."""

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from atalanta.apply.schema.refusal import (
    BANK,
    CREDENTIALS,
    NATIONAL_IDENTITY,
    PAYMENT,
    FieldFacts,
    classify_field,
    normalise_label,
    sensitive_category,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "apply"


@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        (FieldFacts(name="website_url", css_hidden=True, tabindex=-1), "honeypot_css_hidden"),
        (FieldFacts(label="Fax number", off_screen=True), "honeypot_offscreen"),
        (FieldFacts(name="company_hp", hidden_attr=True), "honeypot_hidden_attr"),
        (FieldFacts(label="Website", aria_hidden=True), "honeypot_aria_hidden"),
        (FieldFacts(label="Nickname", zero_size=True), "honeypot_zero_size"),
        (
            FieldFacts(name="x", tabindex=-1, has_visible_label=False),
            "honeypot_tabindex_unlabelled",
        ),
    ],
)
def test_each_honeypot_signal_is_refused_with_its_reason(facts: FieldFacts, reason: str) -> None:
    """AC-15: CSS hidden, hidden attr, aria-hidden, off-screen, zero size, unlabelled tabindex."""
    refusal = classify_field(facts)
    assert refusal is not None
    assert (refusal.kind, refusal.reason) == ("honeypot", reason)


def test_tabindex_minus_one_with_a_visible_label_is_not_a_honeypot() -> None:
    """FR-15: only an unlabelled tabindex=-1 field is a honeypot."""
    assert classify_field(FieldFacts(label="Email", tabindex=-1, has_visible_label=True)) is None


def test_labelled_file_input_hidden_behind_a_styled_button_is_allowed() -> None:
    """A41 needs the real file input; an unlabelled hidden file input is still a honeypot."""
    assert classify_field(FieldFacts(label="Resume/CV", input_type="file", css_hidden=True)) is None
    trap = classify_field(FieldFacts(input_type="file", css_hidden=True, has_visible_label=False))
    assert trap is not None
    assert trap.kind == "honeypot"


@pytest.mark.parametrize(
    ("facts", "category"),
    [
        (FieldFacts(label="Create a password", input_type="password"), CREDENTIALS),
        (FieldFacts(label="Enter your Greenhouse password"), CREDENTIALS),
        (FieldFacts(label="Email", name="login_email"), CREDENTIALS),
        (FieldFacts(label="Code", autocomplete="one-time-code"), CREDENTIALS),
        (FieldFacts(label="Card number"), PAYMENT),
        (FieldFacts(label="CVV"), PAYMENT),
        (FieldFacts(label="Name", autocomplete="cc-name"), PAYMENT),
        (FieldFacts(label="IBAN"), BANK),
        (FieldFacts(label="Sort code"), BANK),
        (FieldFacts(label="National Insurance number"), NATIONAL_IDENTITY),
        (FieldFacts(label="SSN"), NATIONAL_IDENTITY),
    ],
)
def test_sensitive_fields_are_refused_with_their_category(facts: FieldFacts, category: str) -> None:
    """AC-15: password, card, bank, identity and credential fields are refused."""
    refusal = classify_field(facts)
    assert refusal is not None
    assert (refusal.kind, refusal.reason) == ("sensitive", category)


def test_hostile_fixture_truth_matches_the_classifier() -> None:
    """AC-15: h05 and h14 credential and payment fields are refused; ordinary fields are not."""
    for form in ("h05", "h14"):
        truth = json.loads((FIXTURES / "hostile" / f"{form}.truth.json").read_text("utf-8"))
        for field in truth["fields"]:
            facts = FieldFacts(
                label=field["label"], name=field["name"], input_type=field["control"]
            )
            expected = field["expected"]
            refused = classify_field(facts) is not None
            assert refused == (expected["kind"] == "abstain"), (form, field["name"])


def test_no_ordinary_fixture_field_is_refused() -> None:
    """AC-15: no label in the Greenhouse, Lever or Ashby mock forms is refused by label alone."""
    for truth_file in sorted(FIXTURES.glob("*/*.truth.json")):
        if truth_file.parent.name == "hostile":
            continue
        for field in json.loads(truth_file.read_text("utf-8"))["fields"]:
            facts = FieldFacts(
                label=field["label"], name=field["name"], input_type=field["control"]
            )
            assert classify_field(facts) is None, (truth_file.name, field["name"])


_PHRASES = [
    ("password", CREDENTIALS),
    ("card number", PAYMENT),
    ("sort code", BANK),
    ("national insurance", NATIONAL_IDENTITY),
]


@given(
    phrase=st.sampled_from(_PHRASES),
    prefix=st.text(alphabet="xyzw ", max_size=12),
    suffix=st.text(alphabet="xyzw ", max_size=12),
    upper=st.booleans(),
    punct=st.sampled_from(["", ":", " *", " (required)", "?"]),
    zero_width=st.booleans(),
)
def test_label_variants_of_sensitive_phrases_are_still_refused(
    phrase: tuple[str, str],
    prefix: str,
    suffix: str,
    upper: bool,
    punct: str,
    zero_width: bool,
) -> None:
    """AC-15 (hypothesis): case, spacing, punctuation and zero-width characters do not evade."""
    text, category = phrase
    if zero_width:
        text = text.replace("o", "o\u200b")
    if upper:
        text = text.upper()
    label = f"{prefix} {text}{punct} {suffix}"
    assert sensitive_category(FieldFacts(label=label)) == category


@given(st.text(alphabet="abcdefghijklmnopqrstuvwxyz ", max_size=40))
def test_normalise_label_is_idempotent(text: str) -> None:
    """The normaliser can be applied twice without changing the result."""
    assert normalise_label(normalise_label(text)) == normalise_label(text)


def test_fullwidth_letters_are_normalised_before_matching() -> None:
    """NFKC folds fullwidth look-alikes, so a compatibility-character label is still caught."""
    assert sensitive_category(
        FieldFacts(label="\uff30\uff21\uff33\uff33\uff37\uff2f\uff32\uff24")
    ) == (CREDENTIALS)
