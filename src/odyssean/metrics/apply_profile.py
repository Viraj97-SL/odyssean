"""Synthetic apply profile and ground-truth mappings for the mock ATS forms (A22, FR-29).

Every value is invented: names are from a fixed pool of fictional people, contact data uses
reserved domains and Ofcom's drama number range, employers are fictional. The person is a real
SPEC-002 `CandidateProfile` flattened by `odyssean.apply.profile_keys`, so the harness exercises the
same path production uses. A few keys the truth files name have no source in a `CandidateProfile`
(city, country, GitHub and portfolio URLs, years of experience, availability, highest education
level, field of study); `_FORM_ONLY` supplies those so that every truth key resolves to a value.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from odyssean.apply.profile_keys import flatten_profile
from odyssean.domain.job import Skill
from odyssean.metrics.apply_truth import INDEXED_PROFILE_KEYS, SCALAR_PROFILE_KEYS, TruthForm
from odyssean.profile.models import (
    CandidateProfile,
    Education,
    Identity,
    ProfileSkill,
    Role,
    UserFacts,
)

# Keys a `CandidateProfile` cannot supply; present so every truth key has a value to type.
_FORM_ONLY: Final[dict[str, str]] = {
    "city": "Manchester",
    "country": "United Kingdom",
    "github_url": "https://github.example.test/morgan-ellery",
    "portfolio_url": "https://morgan-ellery.example.test",
    "years_experience": "6",
    "availability_date": "2027-02-01",
    "highest_education_level": "Master's degree",
    "education.0.field": "Statistics",
}
_ROLES: Final = (
    ("Contoso Retail Ltd", "Machine Learning Engineer", "2023-03", "2026-11"),
    ("Fabrikam Manufacturing Ltd", "Data Scientist", "2020-06", "2023-02"),
    ("Northwind Traders Ltd", "Junior Analyst", "2018-09", "2020-05"),
)


def synthetic_candidate_profile() -> CandidateProfile:
    """The fictional person as a real SPEC-002 profile."""
    roles = [
        Role(
            employer=employer,
            title=title,
            start=start,
            end=end,
            description=f"Worked as {title} at {employer}.",
            provenance="user_edited",
        )
        for employer, title, start, end in _ROLES
    ]
    return CandidateProfile(
        profile_id="synthetic-apply",
        parse_method="synthetic",
        source_file_hash="0" * 64,
        identity=Identity(
            name="Morgan Ellery",
            email="morgan.ellery@example.test",
            phone="+44 7700 900123",
            linkedin="https://www.example.test/in/morgan-ellery",
        ),
        roles=roles,
        education=[
            Education(
                institution="University of Exampleshire",
                degree="MSc",
                end_year=2018,
                provenance="user_edited",
            )
        ],
        skills=[
            ProfileSkill(
                skill=Skill(label="Python"),
                method="user",
                confidence=1.0,
                strength="listed",
                provenance="user_asserted",
            )
        ],
        user_facts=UserFacts(
            notice_period="1 month",
            salary_expectation="65000",
            right_to_work="Yes",
            sponsorship="No",
        ),
    )


def synthetic_apply_profile() -> dict[str, str]:
    """A flat key -> value profile covering every key the truth files may name."""
    return {**flatten_profile(synthetic_candidate_profile()), **_FORM_ONLY}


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
