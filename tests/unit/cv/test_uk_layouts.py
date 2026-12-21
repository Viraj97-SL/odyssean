"""FR-3, FR-5, FR-14: ten UK CV layouts as plain text, each with a hand-written truth file.

The fixtures in `fixtures/uk_layouts` are synthetic (invented people, employers and addresses,
`example.test` emails, Ofcom drama phone numbers, the non-existent `ZZ` postcode area). Each
`<layout>.txt` has a `<layout>.expected.json` written before the parser was changed. The layouts:
reverse-chronological, skills-based, graduate with education first, academic, a two-column
export flattened to text, a personal statement at the top, a contractor with many short roles,
a career change with a career break, UK public sector / NHS, and a skills matrix.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from odyssean.cv.columns import unfold_columns
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.sections import split_sections
from odyssean.profile.models import CandidateProfile

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "uk_layouts"
LAYOUTS = (
    "reverse_chronological",
    "skills_based",
    "graduate_education_first",
    "academic",
    "two_column_flattened",
    "personal_statement",
    "contractor",
    "career_change",
    "nhs_public_sector",
    "skills_matrix",
)
_PARSED: dict[str, CandidateProfile] = {}


def _text(layout: str) -> str:
    return (FIXTURES / f"{layout}.txt").read_text(encoding="utf-8")


def _expected(layout: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        (FIXTURES / f"{layout}.expected.json").read_text(encoding="utf-8")
    )
    return loaded


def _profile(layout: str) -> CandidateProfile:
    if layout not in _PARSED:
        _PARSED[layout] = parse_cv_text(
            _text(layout), source_file_hash="0" * 64, parse_method="text"
        )
    return _PARSED[layout]


def test_every_fixture_has_a_truth_file_and_is_listed() -> None:
    """The ten layouts are all present, each with its truth file."""
    assert {p.stem for p in FIXTURES.glob("*.txt")} == set(LAYOUTS)
    assert all((FIXTURES / f"{layout}.expected.json").is_file() for layout in LAYOUTS)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_sections(layout: str) -> None:
    """FR-3: the sections found, in reading order, and the referee sections dropped (FR-5)."""
    expected = _expected(layout)
    result = split_sections(unfold_columns(_text(layout)))
    assert [section.kind for section in result.sections] == expected["sections"]
    assert list(result.dropped) == expected["dropped"]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_contact_fields(layout: str) -> None:
    """FR-5: name, email, phone, postcode (and address or LinkedIn where the truth has one)."""
    identity = _profile(layout).identity.model_dump()
    for field, value in _expected(layout)["identity"].items():
        assert identity[field] == value, field


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_roles(layout: str) -> None:
    """FR-3, FR-14: every role with its title, employer and dates, in order, and no others."""
    parsed = [
        {"title": r.title, "employer": r.employer, "start": r.start, "end": r.end}
        for r in _profile(layout).roles
    ]
    assert parsed == _expected(layout)["roles"]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_education(layout: str) -> None:
    """FR-3: every education entry with institution, qualification and years, and no others."""
    parsed = [
        {
            "institution": e.institution,
            "degree": e.degree,
            "start_year": e.start_year,
            "end_year": e.end_year,
        }
        for e in _profile(layout).education
    ]
    assert parsed == _expected(layout)["education"]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_skills(layout: str) -> None:
    """FR-3, FR-13: the listed skills and nothing else (no heading, interest, level or year)."""
    parsed = [skill.skill.label for skill in _profile(layout).skills]
    assert sorted(parsed, key=str.casefold) == sorted(_expected(layout)["skills"], key=str.casefold)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_summary(layout: str) -> None:
    """FR-3: the profile or personal statement is the summary; none is invented."""
    start = _expected(layout)["summary_starts"]
    summary = _profile(layout).summary
    if start is None:
        assert summary is None
    else:
        assert summary is not None
        assert summary.startswith(start)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_layout_spans_are_verified_quotes(layout: str) -> None:
    """FR-4: every role and education entry keeps spans (none was dropped as unverifiable)."""
    profile = _profile(layout)
    assert profile.parse_report.unverified_dropped == 0
    assert all(role.spans for role in profile.roles)
    assert all(entry.spans for entry in profile.education)


def test_protected_and_personal_lines_do_not_leak_into_any_field() -> None:
    """FR-5: date of birth, nationality and right-to-work lines reach no parsed field."""
    for layout in ("nhs_public_sector", "reverse_chronological", "contractor"):
        dumped = _profile(layout).model_dump_json()
        for leak in ("14/03/1988", "Nationality", "Date of Birth", "Right to work", "British"):
            assert leak not in dumped, (layout, leak)
    assert _profile("nhs_public_sector").parse_report.protected_dropped >= 3


def test_career_break_is_reported_not_parsed_as_a_role() -> None:
    """FR-3: a career break is no employer; it is skipped with a warning that says so."""
    profile = _profile("career_change")
    assert not any("break" in f"{r.title} {r.employer}".casefold() for r in profile.roles)
    assert any("career break" in warning for warning in profile.parse_report.warnings)
    assert "bootcamp" not in (profile.roles[0].description or "")
