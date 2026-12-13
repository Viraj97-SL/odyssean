"""FR-14 (AC-14), C42: listed vs evidenced skills, with a year range derived from role dates."""

from odyssean.cv.evidence import apply_evidence
from odyssean.cv.skill_map import map_cv_skills
from odyssean.profile.models import Project, Role, SourceSpan

SPAN = SourceSpan(start=10, end=40, quote="Trained PyTorch models for ranking")


def _role(start: str, end: str | None, description: str, *, spans: bool = True) -> Role:
    return Role(
        employer="Acme",
        title="ML engineer",
        start=start,
        end=end,
        description=description,
        spans=[SPAN] if spans else [],
        provenance="parsed",
    )


def _by_label(skills: list) -> dict:  # type: ignore[type-arg]
    return {s.skill.label: s for s in skills}


def test_ac14_listed_stays_listed_evidenced_gets_span_and_years() -> None:
    """AC-14: PyTorch in a 2019-2023 role description is evidenced with the role span and
    2019-2023; SQL appearing only in the list stays listed with no span and no years."""
    listed = map_cv_skills(["PyTorch", "SQL"])
    roles = [_role("2019-03", "2023-06", "Trained PyTorch models for ranking")]
    result = _by_label(apply_evidence(listed, roles, []))
    assert result["PyTorch"].strength == "evidenced"
    assert result["PyTorch"].evidence == [SPAN]
    assert (result["PyTorch"].first_year, result["PyTorch"].last_year) == (2019, 2023)
    assert result["SQL"].strength == "listed"
    assert result["SQL"].evidence == []
    assert result["SQL"].first_year is None


def test_year_range_spans_several_roles_and_open_role_has_no_end() -> None:
    """The range runs from the earliest start to the latest end; a current role leaves
    `last_year` empty (meaning present) so a parse does not change with the calendar."""
    listed = map_cv_skills(["PyTorch"])
    roles = [
        _role("2016-01", "2018-12", "Built PyTorch prototypes"),
        _role("2021-02", None, "Deployed PyTorch services"),
    ]
    skill = apply_evidence(listed, roles, [])[0]
    assert (skill.first_year, skill.last_year) == (2016, None)


def test_project_description_evidences_without_years() -> None:
    """A project mention is evidence, but a project has no dates, so there is no year range."""
    project = Project(
        name="Ranker", description="A PyTorch ranking model", spans=[SPAN], provenance="parsed"
    )
    skill = apply_evidence(map_cv_skills(["PyTorch"]), [], [project])[0]
    assert skill.strength == "evidenced"
    assert skill.first_year is None


def test_unknown_label_is_matched_by_its_text() -> None:
    """A free-text skill with no ESCO link is still evidenced by a whole-word mention."""
    listed = map_cv_skills(["FooBarDB"])
    roles = [_role("2020-01", "2021-01", "Administered FooBarDB clusters")]
    assert apply_evidence(listed, roles, [])[0].strength == "evidenced"
    roles = [_role("2020-01", "2021-01", "Administered FooBarDBX clusters")]
    assert apply_evidence(listed, roles, [])[0].strength == "listed"


def test_user_asserted_skills_and_inputs_are_not_mutated() -> None:
    """Inputs are immutable; a skill without any role text is returned unchanged."""
    listed = map_cv_skills(["PyTorch"])
    apply_evidence(listed, [_role("2020-01", "2021-01", "Used PyTorch")], [])
    assert listed[0].strength == "listed"
    assert apply_evidence(listed, [_role("2020-01", None, "", spans=False)], []) == listed
