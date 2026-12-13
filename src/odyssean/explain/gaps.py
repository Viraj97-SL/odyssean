"""Gap analysis (FR-24, C59): required skills the CV does not evidence.

A requirement is evidenced when the profile holds the same skill (ESCO URI, else case-folded
label) or one that ESCO links to it. Links that count: "has essential/optional skill" and the
inverse pair, in both directions, and a narrower skill evidencing its broader one (holding
PySpark evidences Spark, not the reverse). Two skills that merely share a parent are not
counted. Each gap carries its ESCO ID (or `unlinked`), a severity and the posting span that
mentions it, and is worded "not evidenced in your CV": it never claims the user lacks the skill.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from odyssean.domain.job import Job, Skill
from odyssean.explain.explanation import posting_span
from odyssean.match.coverage import profile_skill_keys, skill_key
from odyssean.profile.models import ScoringView, SourceSpan
from odyssean.reference.loader import EscoRelation

UNLINKED: Final = "unlinked"
Severity = Literal["essential", "optional"]
_LINKED: Final = frozenset(
    {"hasEssentialSkill", "hasOptionalSkill", "isEssentialForSkill", "isOptionalForSkill"}
)


class Requirement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    skill: Skill
    severity: Severity


class Gap(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    esco_id: str  # the ESCO URI, or `unlinked`
    severity: Severity
    job_evidence: SourceSpan | None = None
    text: str


class EvidenceGraph:
    """Which held ESCO skills evidence a required ESCO skill, from the bundled relations."""

    def __init__(self, evidenced_by: Mapping[str, frozenset[str]]) -> None:
        self._evidenced_by = evidenced_by

    @classmethod
    def from_relations(cls, relations: Iterable[EscoRelation]) -> EvidenceGraph:
        links: dict[str, set[str]] = {}

        def link(required: str, held: str) -> None:
            links.setdefault(required, set()).add(held)

        for rel in relations:
            if rel.relation in _LINKED:
                link(rel.source_uri, rel.target_uri)
                link(rel.target_uri, rel.source_uri)
            elif rel.relation == "broaderSkill":  # the source is narrower than the target
                link(rel.target_uri, rel.source_uri)
            elif rel.relation == "narrowerSkill":  # the target is narrower than the source
                link(rel.source_uri, rel.target_uri)
        return cls({k: frozenset(v) for k, v in links.items()})

    def evidences(self, have: Collection[str], required: str) -> bool:
        return required in have or not self._evidenced_by.get(required, frozenset()).isdisjoint(
            have
        )


def job_requirements(posting: Job) -> list[Requirement]:
    """The posting's skills as requirements.

    The job schema does not mark skills essential or optional yet (see C53), so all are essential.
    """
    return [Requirement(skill=skill, severity="essential") for skill in posting.skills]


def _strongest(requirements: Sequence[Requirement]) -> list[Requirement]:
    """One requirement per skill, in first-seen order, essential winning over optional."""
    chosen: dict[str, Requirement] = {}
    for req in requirements:
        key = skill_key(req.skill)
        current = chosen.get(key)
        if current is None or (current.severity == "optional" and req.severity == "essential"):
            chosen[key] = req
    return list(chosen.values())


def analyse_gaps(
    view: ScoringView,
    requirements: Sequence[Requirement],
    posting: Job,
    graph: EvidenceGraph,
) -> list[Gap]:
    """Requirements not evidenced by the view, essential first, then in posting order."""
    have = profile_skill_keys(view)
    gaps = []
    for req in _strongest(requirements):
        skill = req.skill
        key = skill_key(skill)
        if key in have or (skill.esco_uri and graph.evidences(have, skill.esco_uri)):
            continue
        gaps.append(
            Gap(
                label=skill.label,
                esco_id=skill.esco_uri or UNLINKED,
                severity=req.severity,
                job_evidence=posting_span(posting, skill.label, skill.alias),
                text=f"{skill.label}: not evidenced in your CV",
            )
        )
    return sorted(gaps, key=lambda g: g.severity != "essential")
