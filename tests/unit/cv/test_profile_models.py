"""FR-3, FR-5, FR-26 (AC-3, AC-26), C23: profile models, provenance and the ScoringView."""

import pytest
from pydantic import BaseModel, ValidationError

from odyssean.domain.job import Skill
from odyssean.profile.models import (
    SCHEMA_VERSION,
    CandidateProfile,
    Identity,
    ParseReport,
    Preferences,
    ProfileSkill,
    RedactedEducation,
    RedactedRole,
    Role,
    ScoringSkill,
    ScoringView,
    SourceSpan,
    UserFacts,
)

IDENTITY_FIELDS = {
    "identity",
    "name",
    "email",
    "phone",
    "address",
    "postcode",
    "linkedin",
    "photo",
    "date_of_birth",
    "age",
    "pronouns",
    "nationality",
    "marital_status",
    "user_facts",
    "right_to_work",
    "referees",
}


def _span(start: int = 0, end: int = 6, quote: str = "Python") -> SourceSpan:
    return SourceSpan(page=1, start=start, end=end, quote=quote)


def _profile() -> CandidateProfile:
    skill = ProfileSkill(
        skill=Skill(label="Python", esco_uri="http://data.europa.eu/esco/skill/x"),
        method="alias",
        confidence=0.9,
        evidence=[_span()],
        strength="listed",
        provenance="parsed",
    )
    role = Role(
        employer="Northwind Traders Ltd",
        title="ML Engineer",
        start="2021-03",
        end=None,
        description="Built models.",
        spans=[_span(10, 20, "ML Engineer")],
        provenance="parsed",
    )
    return CandidateProfile(
        profile_id="p-1",
        parse_method="pdfplumber",
        source_file_hash="a" * 64,
        identity=Identity(name="Marlowe Quill", email="marlowe.quill@example.com"),
        summary="Engineer.",
        roles=[role],
        skills=[skill],
        parse_report=ParseReport(unverified_dropped=2, warnings=["thin profile"]),
    )


def _all_field_names(model: type[BaseModel], seen: set[type[BaseModel]] | None = None) -> set[str]:
    seen = seen if seen is not None else set()
    if model in seen:
        return set()
    seen.add(model)
    names = set(model.model_fields)
    for field in model.model_fields.values():
        for arg in _walk(field.annotation):
            if isinstance(arg, type) and issubclass(arg, BaseModel):
                names |= _all_field_names(arg, seen)
    return names


def _walk(annotation: object) -> list[object]:
    found: list[object] = [annotation]
    for arg in getattr(annotation, "__args__", ()):
        found.extend(_walk(arg))
    return found


def test_scoring_view_forbids_extra_and_identity_fields() -> None:
    """FR-26: extra fields are rejected and no identity or protected field exists anywhere."""
    with pytest.raises(ValidationError):
        ScoringView.model_validate({"summary": None, "roles": [], "skills": [], "name": "X"})
    assert not _all_field_names(ScoringView) & IDENTITY_FIELDS


def test_scoring_view_is_frozen_and_schema_versioned() -> None:
    view = ScoringView(summary="s", roles=[], skills=[], education=[], preferences=Preferences())
    assert view.schema_version == SCHEMA_VERSION
    with pytest.raises(ValidationError):
        view.summary = "changed"  # type: ignore[misc]


def test_scoring_models_carry_no_cv_quotes() -> None:
    """Evidence spans quote raw CV text, so the scoring path models cannot hold them."""
    assert "evidence" not in ScoringSkill.model_fields
    assert "spans" not in RedactedRole.model_fields
    assert "spans" not in RedactedEducation.model_fields


def test_profile_round_trips_through_json() -> None:
    profile = _profile()
    again = CandidateProfile.model_validate_json(profile.model_dump_json())
    assert again == profile
    assert again.schema_version == SCHEMA_VERSION


def test_user_facts_default_empty_and_separate_from_identity() -> None:
    """FR-5: user facts are their own model, empty unless the user enters them."""
    facts = _profile().user_facts
    assert facts == UserFacts()
    assert "user_facts" not in Identity.model_fields


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start": -1, "end": 3},
        {"start": 4, "end": 4},
        {"start": 5, "end": 2},
        {"start": 0, "end": 3, "quote": ""},
        {"start": 0, "end": 3, "page": 0},
    ],
)
def test_source_span_validation(kwargs: dict[str, int | str]) -> None:
    base: dict[str, int | str | None] = {"page": 1, "start": 0, "end": 3, "quote": "abc"}
    base.update(kwargs)
    with pytest.raises(ValidationError):
        SourceSpan.model_validate(base)


def test_provenance_and_months_are_validated() -> None:
    with pytest.raises(ValidationError):
        Role(employer="A", title="B", start="March 2021", provenance="parsed")
    with pytest.raises(ValidationError):
        Role(employer="A", title="B", start="2021-13", provenance="parsed")
    with pytest.raises(ValidationError):
        Role(employer="A", title="B", start="2021-03", provenance="invented")


def test_confidence_bounds() -> None:
    with pytest.raises(ValidationError):
        ProfileSkill(
            skill=Skill(label="Python"),
            method="alias",
            confidence=1.5,
            strength="listed",
            provenance="parsed",
        )


def test_end_month_not_before_start() -> None:
    with pytest.raises(ValidationError, match="before"):
        Role(employer="A", title="B", start="2021-03", end="2020-12", provenance="parsed")
