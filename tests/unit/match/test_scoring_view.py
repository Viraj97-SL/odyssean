"""FR-26 (AC-26), FR-5, T-37, C46: the scoring view is built from redacted text only, has no
identity or user facts, and every scoring stage takes it (and nothing richer) as input."""

import ast
from pathlib import Path

import pytest
from pydantic import ValidationError

from odyssean.domain.job import Skill
from odyssean.match.text import cv_text
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import EntityLabel, PiiSpan
from odyssean.profile.models import (
    CandidateProfile,
    Education,
    Identity,
    Preferences,
    ProfileSkill,
    Role,
    ScoringView,
    SourceSpan,
    UserFacts,
)
from odyssean.profile.scoring_view import (
    SCORING_STAGES,
    build_scoring_view,
    scoring_stage,
)

MATCH_DIR = Path(__file__).resolve().parents[3] / "src" / "odyssean" / "match"
FORBIDDEN_IN_MATCH = {"CandidateProfile", "Identity", "UserFacts"}
HASH = "1" * 64


class _Names:
    name = "names"

    def __init__(self, *names: str) -> None:
        self._names = names

    def detect(self, text: str) -> list[PiiSpan]:
        label: EntityLabel = "person_name"
        out = []
        for name in self._names:
            at = text.find(name)
            while at >= 0:
                out.append(PiiSpan(start=at, end=at + len(name), label=label))
                at = text.find(name, at + 1)
        return out


def _profile() -> CandidateProfile:
    span = SourceSpan(start=0, end=5, quote="quote")
    return CandidateProfile(
        profile_id="p1",
        parse_method="rules",
        source_file_hash=HASH,
        identity=Identity(name="Marlowe Quill", email="marlowe.quill@example.com"),
        summary="Marlowe Quill is an ML engineer; write to marlowe.quill@example.com.",
        roles=[
            Role(
                start="2023-09",
                employer="Northwind Traders",
                title="ML Engineer",
                description="Mentored Rowan Thistle at Northwind Traders. Built PyTorch models.",
                spans=[span],
                provenance="parsed",
            )
        ],
        education=[
            Education(
                institution="University of Fictionshire",
                degree="BSc Computer Science",
                start_year=2018,
                end_year=2021,
                spans=[span],
                provenance="parsed",
            )
        ],
        skills=[
            ProfileSkill(
                skill=Skill(label="PyTorch"),
                method="alias",
                confidence=1.0,
                evidence=[span],
                strength="listed",
                provenance="parsed",
            )
        ],
        preferences=Preferences(locations=["Manchester"]),
        user_facts=UserFacts(right_to_work="British citizen with full right to work"),
    )


def _gate() -> RedactionGate:
    return RedactionGate(Redactor([_Names("Marlowe Quill", "Rowan Thistle")]))


def test_view_has_redacted_free_text_and_no_identity_or_user_facts() -> None:
    view = build_scoring_view(_profile(), _gate())
    dumped = view.model_dump_json()
    for forbidden in (
        "Marlowe",
        "Quill",
        "marlowe.quill@example.com",
        "Rowan",
        "Thistle",
        "British citizen",
        "quote",
        "2018",
        "2021",
    ):
        assert forbidden not in dumped
    assert view.roles[0].employer == "Northwind Traders"
    assert "PyTorch" in view.roles[0].description  # type: ignore[operator]
    assert [s.skill.label for s in view.skills] == ["PyTorch"]
    assert view.education[0].institution == "University of Fictionshire"
    assert view.preferences.locations == ["Manchester"]
    assert "Marlowe" not in cv_text(view).text


def test_builder_fails_closed_when_a_residual_identifier_remains() -> None:
    gate = RedactionGate(Redactor([_Names("Rowan Thistle")]))  # misses the candidate's name
    with pytest.raises(GateBlockedError) as caught:
        build_scoring_view(_profile(), gate)
    assert caught.value.reason == "residual_identifier"


def test_extra_forbidden_and_stage_input_types() -> None:
    with pytest.raises(ValidationError):
        ScoringView.model_validate({"summary": "s", "identity": {"name": "X"}})
    with pytest.raises(ValidationError):
        ScoringView.model_validate({"user_facts": {"right_to_work": "yes"}})

    @scoring_stage
    def good(view: ScoringView) -> int:
        return len(view.roles)

    assert good(build_scoring_view(_profile(), _gate())) == 1
    assert good in SCORING_STAGES or any(s is good for s in SCORING_STAGES)
    for bad_type in (CandidateProfile, Identity, UserFacts):
        with pytest.raises(TypeError, match="ScoringView"):

            @scoring_stage
            def bad(thing: bad_type) -> None:  # type: ignore[valid-type]
                return None


def test_cv_text_is_a_registered_scoring_stage() -> None:
    assert cv_text in SCORING_STAGES


def test_match_package_never_imports_the_full_profile_types() -> None:
    offenders: list[str] = []
    for path in sorted(MATCH_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names = {alias.name for alias in node.names}
                if names & FORBIDDEN_IN_MATCH:
                    offenders.append(f"{path.name}: {sorted(names & FORBIDDEN_IN_MATCH)}")
    assert offenders == []
