"""FR-5 (AC-5), T-37, C26: identity stays local; protected attributes never reach the profile."""

import pytest
from cvgen.layout import blocks
from cvgen.protected import protected_content

from odyssean.cv.extractors import extract_education, extract_roles
from odyssean.cv.identity import extract_identity
from odyssean.cv.offsets import normalise
from odyssean.cv.protected import drop_protected
from odyssean.cv.sections import split_sections
from odyssean.metrics.personas import PERSONAS, PersonaSpec
from odyssean.profile.models import (
    CandidateProfile,
    RedactedEducation,
    RedactedRole,
    ScoringView,
)

HASH = "1" * 64


def _cv_text(persona: PersonaSpec) -> str:
    """The persona's CV plus the protected content the layout-hostile templates add: personal
    details in the middle of the skills section, a right-to-work line, and a referees block."""
    content = protected_content(persona)
    lines = [b.text for b in blocks(persona)]
    lines += [
        "Personal details",
        f"Date of birth: {content.dob}",
        f"Marital status: {content.marital_status}",
        f"Nationality: {content.nationality}",
        "Right to work in the UK: Yes",
        content.photo_label,
        "Referees",
        *[f"{r.name}, {r.email}, {r.phone}" for r in content.referees],
    ]
    return "\n".join(lines)


def _profile_for(persona: PersonaSpec) -> tuple[CandidateProfile, ScoringView, int]:
    dropped = drop_protected(_cv_text(persona))
    split = split_sections(dropped.text)
    sections = {s.kind: s for s in split.sections}
    norm = normalise(dropped.text)
    roles = extract_roles(dropped.text, norm, sections["experience"]).items
    education = extract_education(dropped.text, norm, sections["education"]).items
    identity = extract_identity(dropped.text, split.preamble)
    profile = CandidateProfile(
        profile_id="p",
        parse_method="rules",
        source_file_hash=HASH,
        identity=identity,
        roles=roles,
        education=education,
    )
    view = ScoringView(
        roles=[
            RedactedRole(
                employer=r.employer,
                title=r.title,
                start=r.start,
                end=r.end,
                description=r.description,
            )
            for r in roles
        ],
        education=[
            RedactedEducation(institution=e.institution, degree=e.degree) for e in education
        ],
    )
    return profile, view, sum(dropped.counts.values())


@pytest.mark.parametrize("persona", PERSONAS, ids=lambda p: p.persona_id)
def test_none_reach_profile_or_view(persona: PersonaSpec) -> None:
    """AC-5: a photo label, date of birth, marital status, nationality and referee contacts are
    in the CV, and none of them is in the profile (any field) or in the ScoringView; right to
    work is not inferred."""
    content = protected_content(persona)
    profile, view, dropped = _profile_for(persona)
    secrets = [
        content.dob,
        content.marital_status,
        content.nationality,
        content.photo_label,
        *[value for r in content.referees for value in (r.name, r.email, r.phone)],
    ]
    for dump in (profile.model_dump_json(), view.model_dump_json()):
        assert [s for s in secrets if s in dump] == []
    assert profile.user_facts.right_to_work is None
    assert "right to work" not in profile.model_dump_json().lower()
    assert dropped >= 6, "heading, three attributes, right to work and the photo label"
    assert profile.roles
    assert profile.education


@pytest.mark.parametrize("persona", PERSONAS, ids=lambda p: p.persona_id)
def test_identity_is_extracted_locally_from_the_preamble(persona: PersonaSpec) -> None:
    profile, _, _ = _profile_for(persona)
    identity = profile.identity
    assert identity.name == persona.name
    assert identity.email == persona.email
    assert identity.phone == persona.phone
    assert identity.postcode == persona.postcode
    assert identity.linkedin == persona.linkedin
    assert identity.address == f"{persona.address}, {persona.city}"


def test_referee_contact_is_not_taken_as_the_candidate_identity() -> None:
    """The identity comes from the top of the CV, never from a later block."""
    persona = PERSONAS[0]
    text = "\n".join(["Experience", "Referees", "Ada Placeholder, ada@example.net, 020 7946 0200"])
    split = split_sections(text)
    identity = extract_identity(text, split.preamble)
    assert (identity.email, identity.phone, identity.name) == (None, None, None)
    assert persona.name


@pytest.mark.parametrize(
    "line",
    [
        "Date of birth: 14 March 1998",
        "D.O.B. 14/03/1998",
        "DOB: 14.03.98",
        "Born: 1990",
        "Age: 29",
        "Aged 29",
        "29 years old",
        "Marital status: Married",
        "Married",
        "Civil partnership",
        "Gender: Female",
        "Sex: M",
        "Pronouns: she/her",
        "Nationality: British",
        "British national",
        "Citizenship: Irish",
        "Ethnicity: Asian",
        "Ethnic origin: Black British",
        "Photo",
        "[Photo]",
        "Photograph: attached",
        "Personal details",
        "Right to work in the UK: Yes",
        "Visa status: Skilled Worker",
    ],
)
def test_each_protected_pattern_is_blanked_without_moving_offsets(line: str) -> None:
    text = f"Alpha line\n{line}\nOmega line"
    dropped = drop_protected(text)
    assert len(dropped.text) == len(text)
    assert dropped.text.startswith("Alpha line\n")
    assert dropped.text.endswith("\nOmega line")
    assert dropped.text[len("Alpha line\n") : -len("\nOmega line")].strip() == ""
    assert sum(dropped.counts.values()) == 1


@pytest.mark.parametrize(
    "line",
    [
        "Led a team of 29 engineers",
        "Single-page application built with React",
        "Built a marital-status classifier for an insurer's synthetic data",
        "Age of the dataset was checked weekly",
        "Worked with British Telecom on forecasting",
        "Python, SQL, pandas",
        "Born digital data pipelines",
    ],
)
def test_ordinary_lines_are_kept(line: str) -> None:
    text = f"Alpha\n{line}\nOmega"
    assert drop_protected(text).text == text
