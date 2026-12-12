"""FR-4 (AC-4), C22: spans verify against normalised text and map back to the extracted text."""

import unicodedata

from hypothesis import assume, given
from hypothesis import strategies as st

from atalanta.cv.offsets import NormalisedText, normalise, verify_span
from atalanta.cv.verify import verify_profile
from atalanta.domain.job import Skill
from atalanta.profile.models import (
    CandidateProfile,
    Education,
    ProfileSkill,
    Project,
    Role,
    SourceSpan,
)

EXTRACTED = "Built  ﬁne-tuned models\u00a0with machine\n   learning\tpipelines.\u200b"


def _span_of(norm: NormalisedText, quote: str) -> tuple[int, int]:
    start = norm.text.index(quote)
    return start, start + len(quote)


def test_ligature_and_whitespace_variants_pass() -> None:
    """A quote written with plain letters and single spaces verifies against ligature and
    multi-whitespace source text at the offsets in the normalised text."""
    norm = normalise(EXTRACTED)
    quote = "fine-tuned models with machine learning pipelines."
    start, end = _span_of(norm, quote)
    assert verify_span(norm, start, end, quote)
    assert verify_span(norm, start, end, "fine-tuned  models with machine\nlearning pipelines.")


def test_hallucinated_quote_fails() -> None:
    """FR-4: text that is not in the CV never verifies, even at plausible offsets."""
    norm = normalise(EXTRACTED)
    start, end = _span_of(norm, "machine learning")
    assert not verify_span(norm, start, end, "deep learning")


def test_wrong_offsets_fail_even_when_quote_exists() -> None:
    """The quote must sit at the claimed offsets, not merely somewhere in the text."""
    norm = normalise(EXTRACTED)
    start, end = _span_of(norm, "machine learning")
    assert not verify_span(norm, start + 1, end + 1, "machine learning")
    assert not verify_span(norm, 0, 5, "machine learning")


def test_out_of_range_and_empty_spans_fail() -> None:
    norm = normalise("short text")
    assert not verify_span(norm, -1, 3, "sho")
    assert not verify_span(norm, 0, 999, "short text")
    assert not verify_span(norm, 4, 4, "")
    assert not verify_span(norm, 5, 3, "x")


def test_normalisation_collapses_and_strips() -> None:
    norm = normalise("  a \t\n b\u200b\u00adc  ")
    assert norm.text == "a bc"


def test_span_maps_back_to_extracted_text() -> None:
    """C22: a normalised span maps to the original characters it came from."""
    norm = normalise(EXTRACTED)
    start, end = _span_of(norm, "fine-tuned")
    original_start, original_end = norm.to_original(start, end)
    assert EXTRACTED[original_start:original_end] == "ﬁne-tuned"


def test_combining_marks_stay_with_their_base() -> None:
    norm = normalise("Cafe\u0301 au lait")
    assert norm.text == unicodedata.normalize("NFKC", "Cafe\u0301 au lait")
    start, end = _span_of(norm, "Café")
    original_start, original_end = norm.to_original(start, end)
    assert "Cafe\u0301 au lait"[original_start:original_end] == "Cafe\u0301"


@given(st.text(max_size=200))
def test_offset_map_is_consistent(original: str) -> None:
    """Hypothesis: one map entry per output char, monotonic, within bounds."""
    norm = normalise(original)
    assert len(norm.starts) == len(norm.ends) == len(norm.text)
    for start, end in zip(norm.starts, norm.ends, strict=True):
        assert 0 <= start < end <= len(original)
    assert all(a <= b for a, b in zip(norm.starts, norm.starts[1:], strict=False))


@given(st.text(max_size=200))
def test_normalisation_is_idempotent(original: str) -> None:
    once = normalise(original).text
    assert normalise(once).text == once


@given(st.text(max_size=120), st.data())
def test_offset_round_trip(original: str, data: st.DataObject) -> None:
    """Hypothesis: every normalised substring is contained in the normalisation of the
    original slice it maps back to, and verifies at its own offsets."""
    norm = normalise(original)
    if not norm.text:
        return
    start = data.draw(st.integers(0, len(norm.text) - 1))
    end = data.draw(st.integers(start + 1, len(norm.text)))
    piece = norm.text[start:end]
    assume(piece.strip())
    assert verify_span(norm, start, end, piece)
    original_start, original_end = norm.to_original(start, end)
    assert piece.strip() in normalise(original[original_start:original_end]).text


def test_quote_with_leading_space_before_a_combining_mark_verifies() -> None:
    """Regression (found by hypothesis during C24): a space that carries a combining mark is an
    edge space too, so the quote and the slice compare equal after stripping."""
    norm = normalise("0000 \u0304")
    assert verify_span(norm, 4, 6, " \u0304")


# --- C27: profile-level verification (FR-4, AC-4, T-33) ---

CV_TEXT = (
    "Data Analyst, Fictional Analytics Ltd Jan 2020 - Present\n"
    "Built dashboards in Python and SQL.\n"
    "BSc Mathematics, Specimen University\n"
    "Project: Churn model for a telecom."
)


def _span(norm: NormalisedText, quote: str) -> SourceSpan:
    start = norm.text.index(normalise(quote).text)
    return SourceSpan(start=start, end=start + len(normalise(quote).text), quote=quote)


def _profile(**fields: object) -> CandidateProfile:
    return CandidateProfile(
        profile_id="p1",
        parse_method="test",
        source_file_hash="0" * 64,
        **fields,
    )


def _role(norm: NormalisedText, employer: str, title: str, quote: str) -> Role:
    return Role(
        employer=employer,
        title=title,
        start="2020-01",
        spans=[_span(norm, quote)],
        provenance="parsed",
    )


def test_hallucinated_field_dropped() -> None:
    """AC-4, T-33: an employer that is not in the CV text is dropped and counted, even when its
    span quote is a genuine passage; genuine fields stay."""
    norm = normalise(CV_TEXT)
    genuine = _role(norm, "Fictional Analytics Ltd", "Data Analyst",
                    "Data Analyst, Fictional Analytics Ltd")  # fmt: skip
    invented_employer = _role(norm, "Imaginary Corp", "Data Analyst", "Data Analyst, Fictional")
    fake_span = Role(
        employer="Fictional Analytics Ltd",
        title="Data Analyst",
        start="2020-01",
        spans=[SourceSpan(start=0, end=12, quote="Chief Wizard")],
        provenance="parsed",
    )
    no_span = Role(employer="Fictional Analytics Ltd", title="Data Analyst", start="2020-01",
                   provenance="parsed")  # fmt: skip
    result = verify_profile(_profile(roles=[genuine, invented_employer, fake_span, no_span]), norm)
    assert result.roles == [genuine]
    assert result.parse_report.unverified_dropped == 3
    assert any("dropped" in w for w in result.parse_report.warnings)


def test_education_projects_and_skills_are_verified() -> None:
    norm = normalise(CV_TEXT)
    edu = Education(institution="Specimen University", degree="BSc Mathematics",
                    spans=[_span(norm, "BSc Mathematics, Specimen University")],
                    provenance="parsed")  # fmt: skip
    bad_edu = Education(institution="Hogwarts", spans=[_span(norm, "Specimen University")],
                        provenance="parsed")  # fmt: skip
    project = Project(name="Churn model", spans=[_span(norm, "Churn model for a telecom.")],
                      provenance="parsed")  # fmt: skip
    python = ProfileSkill(skill=Skill(label="Python"), method="alias", confidence=0.9,
                          evidence=[_span(norm, "Python")], strength="evidenced",
                          provenance="parsed")  # fmt: skip
    rust = ProfileSkill(skill=Skill(label="Rust"), method="alias", confidence=0.9,
                        evidence=[_span(norm, "Python")], strength="evidenced",
                        provenance="parsed")  # fmt: skip
    unevidenced = ProfileSkill(skill=Skill(label="SQL"), method="alias", confidence=0.9,
                               strength="listed", provenance="parsed")  # fmt: skip
    result = verify_profile(
        _profile(education=[edu, bad_edu], projects=[project], skills=[python, rust, unevidenced]),
        norm,
    )
    assert result.education == [edu]
    assert result.projects == [project]
    assert result.skills == [python]
    assert result.parse_report.unverified_dropped == 3


def test_user_provenance_is_not_dropped() -> None:
    """The user's own edits and assertions have no source text to verify against."""
    norm = normalise(CV_TEXT)
    asserted = Role(employer="Placeholder Works", title="Lead", start="2022-05",
                    provenance="user_asserted")  # fmt: skip
    result = verify_profile(_profile(roles=[asserted]), norm)
    assert result.roles == [asserted]
    assert result.parse_report.unverified_dropped == 0


def test_whitespace_and_ligature_differences_still_verify() -> None:
    """FR-4: verification is after normalisation, so extraction noise does not drop a field."""
    noisy = "Data  Analyst,\u00a0Fictional\nAnalytics Ltd\u200b"
    norm = normalise(noisy)
    role = _role(norm, "Fictional Analytics Ltd", "Data Analyst",
                 "Data Analyst, Fictional Analytics Ltd")  # fmt: skip
    assert verify_profile(_profile(roles=[role]), norm).roles == [role]
