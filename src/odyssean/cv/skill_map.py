"""CV skill mapper (FR-13): the same lexicon and function that jobs use.

A listed CV label goes through `enrich.skills.extract_skills`, so "PyTorch" on a CV and in a
posting yield the identical canonical `Skill`. A label the lexicon does not know is kept as
free text with `esco_uri = None` and confidence 0, never dropped. Evidence strength is `listed`
here; C42 upgrades it from role dates.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from odyssean.domain.job import Skill
from odyssean.enrich.skills import extract_skills
from odyssean.profile.models import ProfileSkill, Provenance, SkillMethod
from odyssean.reference.skills import alias_tokens, words

MAX_LABEL_CHARS: Final = 100
EXACT_CONFIDENCE: Final = 1.0
PARTIAL_CONFIDENCE: Final = 0.6
UNMAPPED_CONFIDENCE: Final = 0.0


def _confidence(label: str, skill: Skill) -> float:
    """Exact when the alias is the whole label, otherwise the label only mentions the skill."""
    if skill.alias is not None and alias_tokens(skill.alias) == alias_tokens(label):
        return EXACT_CONFIDENCE
    return PARTIAL_CONFIDENCE


def key_of(skill: Skill) -> str:
    """Identity of a skill: its ESCO URI, else its lower-cased label."""
    return skill.esco_uri or skill.label.casefold()


def _profile_skill(
    skill: Skill, confidence: float, method: SkillMethod, provenance: Provenance
) -> ProfileSkill:
    return ProfileSkill(
        skill=skill,
        method=method,
        confidence=confidence,
        strength="listed",
        provenance=provenance,
    )


def map_cv_skills(
    labels: Iterable[str],
    *,
    provenance: Provenance = "parsed",
    method_override: SkillMethod | None = None,
) -> list[ProfileSkill]:
    """Map listed labels in order; one entry per canonical skill, unknown labels kept."""
    method: SkillMethod = method_override or "alias"
    result: dict[str, ProfileSkill] = {}
    for raw in labels:
        label = " ".join(raw.split())[:MAX_LABEL_CHARS].strip()
        if not label or not words(label):
            continue
        found = extract_skills(label)
        entries = (
            [(skill, _confidence(label, skill)) for skill in found]
            if found
            else [(Skill(label=label), UNMAPPED_CONFIDENCE)]
        )
        for skill, confidence in entries:
            result.setdefault(key_of(skill), _profile_skill(skill, confidence, method, provenance))
    return list(result.values())


def map_cv_text(text: str, *, provenance: Provenance = "parsed") -> list[ProfileSkill]:
    """Skills mentioned in running CV text, through the same extractor as job descriptions."""
    return [
        _profile_skill(skill, EXACT_CONFIDENCE, "alias", provenance)
        for skill in extract_skills(text)
    ]
