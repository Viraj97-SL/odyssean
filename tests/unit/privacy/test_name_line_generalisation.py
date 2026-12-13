"""FR-8, EXP-009 held-out evaluation: the pattern-only name rule on header shapes it never saw.

The first rule found the name only on a header-shaped first line followed by contact details. The
held-out PII set added a job title above the name, a name in capitals, an honorific with
credentials, and contact details that sit at the end of the document. A line that is not a name
(a job title, `Curriculum Vitae`) must still never be redacted as one.
"""

import pytest

from odyssean.privacy.redaction import Redactor

CONTACT = "ada.example@example.net | 07700 900123\n10 Specimen Lane, Leeds ZZ9 9ZZ\n"
BODY = "Summary\nBuilds models.\nExperience\nEngineer, Northwind Labs\nJan 2021 - Present\n"


def _names(text: str) -> list[str]:
    return [text[s.start : s.end] for s in Redactor().spans(text) if s.label == "person_name"]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        (f"Machine Learning Engineer\nAda Example\n{CONTACT}{BODY}", "Ada Example"),
        (f"ADA EXAMPLE\n{CONTACT}{BODY}", "ADA EXAMPLE"),
        (f"Dr Ada Example, MSc\n{CONTACT}{BODY}", "Ada Example"),
        (f"Ada Example\n{BODY}Skills\nPython\n{CONTACT}", "Ada Example"),
        (f"Ada Example\nData Engineer\n{BODY}{CONTACT}", "Ada Example"),
    ],
)
def test_name_is_found_in_other_header_shapes(text: str, name: str) -> None:
    """FR-8: title first, capitals, honorific and credentials, contact details at the end."""
    assert _names(text) == [name]


@pytest.mark.parametrize(
    "text",
    [
        f"Curriculum Vitae\n{CONTACT}{BODY}",
        f"Machine Learning Engineer\n{CONTACT}{BODY}",
        f"Machine Learning Engineer\n{BODY}",
        f"Ada Example\n{BODY}",  # no contact details anywhere: still not read as a name
    ],
)
def test_lines_that_are_not_names_stay(text: str) -> None:
    """FR-8: a document title, a job title, or a header with no contact details is kept."""
    assert _names(text) == []


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("Ada\nExample\n", "Ada\nExample"),
        ("Ada Example (she/her)\n", "Ada Example (she/her)"),
        ("Ada Example (they/them)\n", "Ada Example (they/them)"),
        ("Ada Example (He / Him)\n", "Ada Example (He / Him)"),
    ],
)
def test_split_names_and_trailing_pronouns_are_redacted(header: str, name: str) -> None:
    """FR-8, FR-5: a name over two lines, or followed by pronouns, is one redacted span; the
    pronouns are a protected attribute and go with it."""
    text = f"{header}{CONTACT}{BODY}"
    assert _names(text) == [name]


def test_two_unrelated_single_word_lines_are_not_a_name() -> None:
    """FR-8: `Curriculum` then `Vitae`, or a heading word, never become a name."""
    assert _names(f"Curriculum\nVitae\n{CONTACT}{BODY}") == []
    assert _names(f"Summary\nExperience\n{CONTACT}{BODY}") == []


def test_later_mention_over_a_line_break_is_found() -> None:
    text = f"Ada Example\n{CONTACT}{BODY}Referred by Ada\nExample.\n"
    assert len(_names(text)) == 2


# --- EXP-009 round 3: unicode names, header shapes, a pronoun line -----------------------------


@pytest.mark.parametrize(
    "name",
    ["Zoë Okonkwo-Reyes", "José Álvarez", "Siobhán O'Neill", "Łukasz Wiśniewski"],
)
def test_unicode_names_are_redacted_everywhere(name: str) -> None:
    """FR-8: an accented, hyphenated or apostrophed name is found in the header and later."""
    text = f"{name}\n{CONTACT}{BODY}Referred by {name}.\n"
    assert _names(text) == [name, name]


def test_surname_comma_forename_is_redacted_in_both_orders() -> None:
    """FR-8: `Example, Ada` in the header and `Ada Example` later are one person."""
    text = f"Example, Ada\n{CONTACT}{BODY}Worked with Ada Example.\n"
    assert _names(text) == ["Example, Ada", "Ada Example"]


def test_name_then_title_after_a_bar_redacts_only_the_name() -> None:
    text = f"Ada Example | Senior Data Scientist\n{CONTACT}{BODY}"
    assert _names(text) == ["Ada Example"]


def test_three_word_name_over_two_lines_is_redacted_whole() -> None:
    text = f"Rhys Penhallow\nAshdown (he/him)\n{CONTACT}{BODY}"
    assert [n.replace("\n", " ") for n in _names(text)] == ["Rhys Penhallow Ashdown (he/him)"]


def test_standalone_pronoun_line_in_the_header_is_redacted() -> None:
    """FR-8, FR-5: pronouns on a line of their own go with the name."""
    text = f"Ada Example\nshe/her\n{CONTACT}{BODY}"
    redacted = Redactor().redact(text).text
    assert "she/her" not in redacted
    assert "Ada" not in redacted
