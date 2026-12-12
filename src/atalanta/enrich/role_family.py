"""Role-family classifier (FR-21): ordered keyword rules on the title, `other` when none match.

Ported from the v0.x `role_classifier` (most-specific-first, first match wins) and widened to
the full taxonomy. Folding decisions: computer-vision, NLP and speech engineers are
`ml_engineer`; "<AI/ML/NLP> scientist" is `data_scientist`; "research scientist/engineer" and
"applied scientist" are `research`; "analytics engineer" is `data_engineer`.

The description is a fallback only for generic technical titles (for example "Engineer II"),
and only its opening is read, so a passing mention never decides the family.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from atalanta.domain.job import RoleFamily

DESCRIPTION_FALLBACK_CHARS: Final = 300
_GAP = r"[\w\s/&,().-]{0,25}?"
_ENGINEER = r"(?:engineer(?:ing)?|developer|programmer)"
_ML_DOMAIN = (
    r"(?:machine\s*learning|ml|deep\s*learning|computer\s*vision|cv|nlp|"
    r"natural\s+language\s+processing|vision|speech(?:\s+recognition)?|perception|"
    r"reinforcement\s+learning|applied\s+ml)"
)
_AI_DOMAIN = (
    r"(?:ai|artificial\s+intelligence|llm|genai|gen\s*ai|generative\s+ai|"
    r"ai\s*/\s*ml|ml\s*/\s*ai|agentic\s+ai)"
)
_SENIOR_OF = r"(?:head|director|vp|vice\s+president)\s+of\s+(?:the\s+)?"
_SCIENCE_DOMAIN = (
    r"(?:ml|ai|nlp|machine\s+learning|deep\s+learning|natural\s+language\s+processing|"
    r"computer\s+vision)"
)

_RULES: Final[tuple[tuple[RoleFamily, tuple[str, ...]], ...]] = (
    (
        RoleFamily.MLOPS,
        (
            r"mlops|llmops|ml\s*ops",
            r"(?:ml|machine\s+learning)\s+(?:platform|infra(?:structure)?|operations)",
        ),
    ),
    (
        RoleFamily.RESEARCH,
        (
            r"research\s+(?:scientist|engineer)s?",
            r"applied\s+scientist",
            rf"{_ML_DOMAIN}\s+researcher|ai\s+researcher",
            r"^(?=.*\bresearch\s+(?:associate|fellow|assistant)\b)"
            rf"(?=.*\b{_ML_DOMAIN}\b)",
        ),
    ),
    (
        RoleFamily.AI_ENGINEER,
        (
            rf"{_AI_DOMAIN}{_GAP}\b(?:{_ENGINEER}|architect)",
            r"prompt\s+engineer",
            rf"{_SENIOR_OF}(?:ai|artificial\s+intelligence|generative\s+ai)",
        ),
    ),
    (
        RoleFamily.ML_ENGINEER,
        (
            rf"{_ML_DOMAIN}{_GAP}\b{_ENGINEER}",
            rf"{_SENIOR_OF}(?:machine\s+learning|ml)",
        ),
    ),
    (
        RoleFamily.DATA_SCIENTIST,
        (
            r"data\s+scien(?:ce|tists?)",
            r"decision\s+scientist",
            rf"{_SCIENCE_DOMAIN}\s+scientist",
        ),
    ),
    (
        RoleFamily.DATA_ENGINEER,
        (
            r"data\s+(?:engineer(?:ing)?|platform\s+engineer|architect|pipeline)",
            r"(?:big\s+data|etl)\s+(?:developer|engineer)",
            r"analytics\s+engineer",
        ),
    ),
    (
        RoleFamily.ANALYST,
        (
            r"data\s+analy(?:st|tics)",
            r"(?:bi|business\s+intelligence)\s+(?:analyst|developer|engineer)",
            r"(?:product|insights?|reporting|analytics)\s+analyst",
        ),
    ),
)
_COMPILED: Final[tuple[tuple[RoleFamily, re.Pattern[str]], ...]] = tuple(
    (family, re.compile(r"(?:\b(?:" + "|".join(parts) + r")\b)", re.IGNORECASE | re.DOTALL))
    for family, parts in _RULES
)
_GENERIC_TITLE = re.compile(
    r"\b(?:engineer|scientist|developer|analyst|specialist|researcher|architect|programmer)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RoleFamilyMatch:
    """The family, the rule that produced it (None for `other`) and where it matched."""

    family: RoleFamily
    rule: str | None
    source: Literal["title", "description", "none"]


def _first_match(text: str) -> RoleFamily | None:
    for family, pattern in _COMPILED:
        if pattern.search(text):
            return family
    return None


def classify_role_family(title: str, description: str | None = None) -> RoleFamilyMatch:
    """Classify a posting; `other` when no rule matches (never a guess, FR-21)."""
    clean_title = " ".join(title.split())
    family = _first_match(clean_title)
    if family is not None:
        return RoleFamilyMatch(family, family.value, "title")
    if description and _GENERIC_TITLE.search(clean_title):
        opening = " ".join(description[: DESCRIPTION_FALLBACK_CHARS * 2].split())
        family = _first_match(opening[:DESCRIPTION_FALLBACK_CHARS])
        if family is not None:
            return RoleFamilyMatch(family, family.value, "description")
    return RoleFamilyMatch(RoleFamily.OTHER, None, "none")
