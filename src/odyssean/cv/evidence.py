"""Evidence strength and derived year ranges for profile skills (FR-14, AC-14, C42).

A skill listed only in a skills section is `listed`. One that also appears in a role or project
description is `evidenced`: the spans of those roles or projects are added as evidence, and the
dates of the roles give a year range (earliest start to latest end; `last_year` stays None while
a role is still running, so the result does not depend on today's date). Mentions are found with
the same extractor and lexicon the jobs use; a label the lexicon does not know falls back to a
whole-word match on its text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from odyssean.cv.skill_map import key_of
from odyssean.enrich.skills import extract_skills
from odyssean.profile.models import ProfileSkill, Project, Role, SourceSpan


def _mentioned(skill: ProfileSkill, text: str, found: set[str]) -> bool:
    if skill.skill.esco_uri is not None or skill.skill.alias is not None:
        return key_of(skill.skill) in found
    pattern = rf"(?<!\w){re.escape(skill.skill.label)}(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _year(month: str) -> int:
    return int(month[:4])


def _mentions[T: (Role, Project)](skill: ProfileSkill, items: Sequence[T]) -> list[T]:
    hits: list[T] = []
    for item in items:
        text = item.description or ""
        if text and _mentioned(skill, text, {key_of(s) for s in extract_skills(text)}):
            hits.append(item)
    return hits


def _years(roles: Sequence[Role]) -> tuple[int | None, int | None]:
    if not roles:
        return None, None
    first = min(_year(role.start) for role in roles)
    if any(role.end is None for role in roles):
        return first, None
    return first, max(_year(role.end) for role in roles if role.end is not None)


def _spans(existing: Sequence[SourceSpan], items: Sequence[Role | Project]) -> list[SourceSpan]:
    merged = list(existing)
    for item in items:
        merged.extend(span for span in item.spans[:1] if span not in merged)
    return merged


def apply_evidence(
    skills: Sequence[ProfileSkill], roles: Sequence[Role], projects: Sequence[Project]
) -> list[ProfileSkill]:
    """New skills with strength, evidence spans and year range filled in from the descriptions."""
    result: list[ProfileSkill] = []
    for skill in skills:
        in_roles = _mentions(skill, roles)
        in_projects = _mentions(skill, projects)
        if not in_roles and not in_projects:
            result.append(skill)
            continue
        first, last = _years(in_roles)
        result.append(
            skill.model_copy(
                update={
                    "strength": "evidenced",
                    "evidence": _spans(skill.evidence, [*in_roles, *in_projects]),
                    "first_year": first,
                    "last_year": last,
                }
            )
        )
    return result
