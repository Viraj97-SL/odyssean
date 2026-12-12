"""Synthetic apply profile and ground-truth mappings for the mock ATS forms (A22, FR-29).

Every value is invented: names are from a fixed pool of fictional people, contact data uses
reserved domains and Ofcom's drama number range, employers are fictional. The profile covers
every profile key the 20 snapshot truth files refer to, so the mapping harness (A57) and the fill
tests (A39) can resolve "field -> key -> value" without touching real data.

The SPEC-002 profile generator (C23) is not on this branch; this module is the stand-in with the
same role and should be replaced by it when the lanes merge (see docs/plans/notes/A22.md).
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from mock_ats.truth import INDEXED_PROFILE_KEYS, SCALAR_PROFILE_KEYS, TruthForm

_SCALARS: Final[dict[str, str]] = {
    "first_name": "Morgan",
    "last_name": "Ellery",
    "full_name": "Morgan Ellery",
    "email": "morgan.ellery@example.test",
    "phone": "+44 7700 900123",
    "city": "Manchester",
    "country": "United Kingdom",
    "linkedin_url": "https://www.example.test/in/morgan-ellery",
    "github_url": "https://github.example.test/morgan-ellery",
    "portfolio_url": "https://morgan-ellery.example.test",
    "current_employer": "Contoso Retail Ltd",
    "current_title": "Machine Learning Engineer",
    "years_experience": "6",
    "notice_period": "1 month",
    "salary_expectation": "65000",
    "availability_date": "2027-02-01",
    "right_to_work_uk": "Yes",
    "requires_sponsorship": "No",
    "highest_education_level": "Master's degree",
}
_EMPLOYERS: Final = (
    ("Contoso Retail Ltd", "Machine Learning Engineer", "2023-03-01", "2026-11-30"),
    ("Fabrikam Manufacturing Ltd", "Data Scientist", "2020-06-01", "2023-02-28"),
    ("Northwind Traders Ltd", "Junior Analyst", "2018-09-01", "2020-05-31"),
)
_SCHOOLS: Final = (("University of Exampleshire", "MSc", "Statistics", "2018"),)

assert set(_SCALARS) == SCALAR_PROFILE_KEYS, "profile and truth vocabularies must agree"


def synthetic_apply_profile() -> dict[str, str]:
    """A flat key -> value profile covering every key the truth files may name."""
    profile = dict(_SCALARS)
    for i, (employer, title, start, end) in enumerate(_EMPLOYERS):
        profile[f"work_history.{i}.employer"] = employer
        profile[f"work_history.{i}.title"] = title
        profile[f"work_history.{i}.start_date"] = start
        profile[f"work_history.{i}.end_date"] = end
        profile[f"work_history.{i}.summary"] = f"Worked as {title} at {employer}."
    for i, (school, degree, field, year) in enumerate(_SCHOOLS):
        profile[f"education.{i}.institution"] = school
        profile[f"education.{i}.degree"] = degree
        profile[f"education.{i}.field"] = field
        profile[f"education.{i}.end_year"] = year
    return profile


def expected_mapping(form: TruthForm) -> dict[str, str | None]:
    """Field name -> profile key (or `file:<role>`), true by construction; None when not mapped."""
    result: dict[str, str | None] = {}
    for field in form.fields:
        expected = field.expected
        if expected.kind == "profile":
            result[field.name] = expected.key
        elif expected.kind == "file":
            result[field.name] = f"file:{expected.role}"
        else:
            result[field.name] = None
    return result


def is_known_profile_key(key: str) -> bool:
    return key in SCALAR_PROFILE_KEYS or bool(INDEXED_PROFILE_KEYS.match(key))


def fixture_truth_files(root: Path) -> list[Path]:
    """The truth files of the three ATS packs (the hostile pack has no mapping truth)."""
    return sorted(
        p for pack in ("greenhouse", "lever", "ashby") for p in (root / pack).glob("*.truth.json")
    )
