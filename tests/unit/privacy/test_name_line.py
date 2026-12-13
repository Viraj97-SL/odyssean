"""FR-8, EXP-009: the candidate's own name is found without a model, from the CV header.

Patterns alone missed every candidate name (name recall 0.50 in the C66 baseline). The identity
extractor already knows which header line is the name; the redactor now uses it, but only when
the header also carries contact details, so a job title at the top of a CV is not a name.
"""

from odyssean.privacy.redaction import Redactor

HEADER = "Ada Example\nada.example@example.net | 07700 900123\n10 Specimen Lane, London ZZ9 9ZZ\n"


def _removed(text: str) -> list[str]:
    redactor = Redactor()
    return [text[s.start : s.end] for s in redactor.spans(text) if s.label == "person_name"]


def test_header_name_is_redacted_with_its_later_mentions() -> None:
    """FR-8: the name line is a person_name span, and so is the same name further down."""
    text = f"{HEADER}Summary\nCV of ada example, engineer.\n"
    assert _removed(text) == ["Ada Example", "ada example"]
    assert "Ada Example" not in Redactor().redact(text).text


def test_a_title_line_without_contact_details_is_not_a_name() -> None:
    """FR-8: no contact lines in the header, so `Machine Learning Engineer` stays."""
    text = "Machine Learning Engineer\nSummary\nBuilt models.\n"
    assert _removed(text) == []


def test_a_skill_in_the_name_position_is_kept() -> None:
    """FR-8: `Apache Spark` over contact lines is a lexicon term, not a person."""
    text = "Apache Spark\nada@example.net\nSummary\nBuilt pipelines.\n"
    assert _removed(text) == []


def test_name_after_the_first_heading_is_not_taken_from_the_body() -> None:
    """FR-8: only the preamble can name the candidate, never a line in the body."""
    text = "ada@example.net\nExperience\nGrace Hopper\nSummary\nx\n"
    assert _removed(text) == []
