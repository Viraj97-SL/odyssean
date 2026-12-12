"""Verify parsed profile fields against the source text (FR-4, C27; threat T-33).

A parsed field survives only if every source span it claims occurs at its offsets in the
normalised text (`verify_span`) AND each string it asserts (employer, title, institution, degree,
name, skill label) occurs in the quotes of those spans. The second check stops an invented value
that borrows a genuine quote. Failing fields are dropped whole (nothing is repaired), counted in
`ParseReport.unverified_dropped` and never reach the profile. Fields the user entered
(`user_edited`, `user_asserted`) have no source text and are kept.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from atalanta.cv.offsets import NormalisedText, normalise, verify_span
from atalanta.profile.models import (
    CandidateProfile,
    Education,
    ProfileSkill,
    Project,
    Role,
    SourceSpan,
)

DROP_WARNING: Final = (
    "{count} parsed field(s) could not be verified against the CV text and were dropped"
)


def _spans_hold(spans: Sequence[SourceSpan], norm: NormalisedText) -> bool:
    return bool(spans) and all(verify_span(norm, s.start, s.end, s.quote) for s in spans)


def _quoted(spans: Sequence[SourceSpan]) -> str:
    return " ".join(normalise(s.quote).text for s in spans).casefold()


def _in_quotes(values: Sequence[str | None], spans: Sequence[SourceSpan]) -> bool:
    quoted = _quoted(spans)
    return all(normalise(v).text.casefold() in quoted for v in values if v)


def _role_ok(role: Role, norm: NormalisedText) -> bool:
    return _spans_hold(role.spans, norm) and _in_quotes(
        [role.employer, role.title, role.description], role.spans
    )


def _education_ok(item: Education, norm: NormalisedText) -> bool:
    return _spans_hold(item.spans, norm) and _in_quotes([item.institution, item.degree], item.spans)


def _project_ok(item: Project, norm: NormalisedText) -> bool:
    return _spans_hold(item.spans, norm) and _in_quotes([item.name, item.description], item.spans)


def _skill_ok(item: ProfileSkill, norm: NormalisedText) -> bool:
    if not _spans_hold(item.evidence, norm):
        return False
    if item.method != "alias":
        return True
    quoted = _quoted(item.evidence)
    names = [n for n in (item.skill.label, item.skill.alias) if n]
    return any(normalise(n).text.casefold() in quoted for n in names)


def _keep[T](
    items: Sequence[T],
    check: Callable[[T, NormalisedText], bool],
    provenance: Callable[[T], str],
    norm: NormalisedText,
) -> list[T]:
    return [i for i in items if provenance(i) != "parsed" or check(i, norm)]


def verify_profile(profile: CandidateProfile, norm: NormalisedText) -> CandidateProfile:
    """A copy of `profile` with unverifiable parsed fields removed and counted."""
    roles = _keep(profile.roles, _role_ok, lambda r: r.provenance, norm)
    education = _keep(profile.education, _education_ok, lambda e: e.provenance, norm)
    projects = _keep(profile.projects, _project_ok, lambda p: p.provenance, norm)
    skills = _keep(profile.skills, _skill_ok, lambda s: s.provenance, norm)
    dropped = sum(
        len(before) - len(after)
        for before, after in (
            (profile.roles, roles),
            (profile.education, education),
            (profile.projects, projects),
            (profile.skills, skills),
        )
    )
    report = profile.parse_report
    if dropped:
        report = report.model_copy(
            update={
                "unverified_dropped": report.unverified_dropped + dropped,
                "warnings": [*report.warnings, DROP_WARNING.format(count=dropped)],
            }
        )
    return profile.model_copy(
        update={
            "roles": roles,
            "education": education,
            "projects": projects,
            "skills": skills,
            "parse_report": report,
        }
    )
