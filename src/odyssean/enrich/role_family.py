"""Role-family classifier (FR-21): ordered keyword rules on the title, `other` when none match.

Ported from the v0.x `role_classifier` (most-specific-first, first match wins) and widened to
the full taxonomy. SPEC-006 FR-20 adds IT families (software, front end, back end, mobile,
DevOps/SRE, cloud, network, security, QA, support, systems and database administration,
architecture, technical management, UX/UI); their rules run after the AI/ML ones, so those are
unchanged (FR-21). Folding decisions: computer-vision, NLP and speech engineers are
`ml_engineer`; "<AI/ML/NLP> scientist" is `data_scientist`; "research scientist/engineer" and
"applied scientist" are `research`; "analytics engineer" is `data_engineer`.

The description is a fallback only for generic technical titles (for example "Engineer II"),
and only its opening is read, so a passing mention never decides the family.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from odyssean.domain.job import RoleFamily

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

_STACK = r"(?:java|python|golang|ruby|php|node|rust|scala|kotlin|dotnet)"
_ARCHITECT_OR_ENGINEER = r"(?:engineer|architect|consultant|administrator|specialist)"

# IT families beyond AI/ML (SPEC-006 FR-20). They are a second tier, tried only when the AI/ML
# rules found nothing (FR-21); within this block the specific ones run first.
_IT_RULES: Final[tuple[tuple[RoleFamily, tuple[str, ...]], ...]] = (
    (
        RoleFamily.SECURITY_ENGINEER,
        (
            r"(?:cyber\s*)?security\s+(?:engineer|analyst|architect|consultant|specialist|officer)",
            r"information\s+security|infosec|appsec|devsecops",
            r"penetration\s+tester|pen\s*tester|soc\s+analyst",
        ),
    ),
    (
        RoleFamily.QA_TEST_ENGINEER,
        (
            r"qa\s+(?:engineer|analyst|tester|lead|automation)|quality\s+assurance",
            r"test\s+(?:engineer|analyst|automation|lead|manager)",
            r"(?:software|automation|manual)\s+tester|sdet",
            r"software\s+(?:development\s+)?engineer\s+in\s+test",
        ),
    ),
    (
        RoleFamily.NETWORK_ENGINEER,
        (
            r"network\s+(?:engineer|administrator|architect|technician|analyst|specialist)",
            r"noc\s+(?:engineer|analyst|technician)|wireless\s+engineer",
        ),
    ),
    (
        RoleFamily.DATABASE_ADMINISTRATOR,
        (
            r"database\s+(?:administrator|engineer|developer|reliability\s+engineer)",
            r"dba|sql\s+developer",
        ),
    ),
    (
        RoleFamily.DEVOPS_SRE,
        (
            r"devops|site\s+reliability|sre",
            r"(?:platform|release|build|reliability)\s+engineer",
        ),
    ),
    (
        RoleFamily.CLOUD_INFRASTRUCTURE,
        (
            rf"cloud\s+{_ARCHITECT_OR_ENGINEER}",
            r"infrastructure\s+(?:engineer|architect)",
            r"(?:aws|azure|gcp)\s+(?:engineer|architect)",
        ),
    ),
    (
        RoleFamily.SYSTEMS_ADMINISTRATOR,
        (
            r"sys(?:tems?)?\s*admin(?:istrator)?",
            r"(?:linux|windows|unix)\s+(?:administrator|engineer)",
            r"it\s+administrator|systems?\s+engineer",
        ),
    ),
    (
        RoleFamily.IT_SUPPORT,
        (
            r"(?:it|desktop|technical|application|service\s+desk|help\s*desk)\s+support",
            r"help\s*desk|service\s+desk",
            r"support\s+(?:engineer|technician|analyst)",
            r"(?:it|field|computer)\s+technician",
        ),
    ),
    (
        RoleFamily.MOBILE_ENGINEER,
        (rf"(?:ios|android|mobile|flutter|react\s+native){_GAP}\b{_ENGINEER}",),
    ),
    (
        RoleFamily.FRONTEND_ENGINEER,
        (
            rf"front[\s-]*end{_GAP}\b{_ENGINEER}",
            r"(?:react|angular|vue|ui|web|javascript|typescript)\s+(?:engineer|developer)",
        ),
    ),
    (
        RoleFamily.BACKEND_ENGINEER,
        (
            rf"back[\s-]*end{_GAP}\b{_ENGINEER}",
            r"full[\s-]*stack",
            rf"{_STACK}\s+(?:engineer|developer)",
        ),
    ),
    (
        RoleFamily.SOLUTIONS_ARCHITECT,
        (r"(?:solutions?|enterprise|technical|software|systems?)\s+architect",),
    ),
    (
        RoleFamily.UX_UI_DESIGNER,
        (
            r"(?:ux|ui|product|interaction)\s+designer|ux\s*/\s*ui|ui\s*/\s*ux",
            r"ux\s+researcher|user\s+experience",
        ),
    ),
    (
        RoleFamily.TECHNICAL_MANAGER,
        (
            r"(?:product|project|programme|program|delivery|engineering|it)\s+manager",
            r"scrum\s+master|product\s+owner|head\s+of\s+engineering",
        ),
    ),
    (
        RoleFamily.SOFTWARE_ENGINEER,
        (
            r"software\s+(?:engineer(?:ing)?|developer)|programmer",
            r"(?:applications?)\s+developer",
            r"member\s+of\s+technical\s+staff",
        ),
    ),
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
Compiled = tuple[tuple[RoleFamily, re.Pattern[str]], ...]


def _compile(rules: tuple[tuple[RoleFamily, tuple[str, ...]], ...]) -> Compiled:
    flags = re.IGNORECASE | re.DOTALL
    return tuple(
        (family, re.compile(r"(?:\b(?:" + "|".join(parts) + r")\b)", flags))
        for family, parts in rules
    )


_AI_ML_COMPILED: Final = _compile(_RULES)
_IT_COMPILED: Final = _compile(_IT_RULES)
# AI/ML is decided in full (title, then description fallback) before any IT rule is tried, so
# every posting the AI/ML rules classified before SPEC-006 keeps that family (FR-21).
_TIERS: Final = (_AI_ML_COMPILED, _IT_COMPILED)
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


def _first_match(text: str, rules: Compiled) -> RoleFamily | None:
    for family, pattern in rules:
        if pattern.search(text):
            return family
    return None


def _classify_with(rules: Compiled, title: str, opening: str | None) -> RoleFamilyMatch | None:
    """One tier: the title first, then the description opening when the title is generic."""
    family = _first_match(title, rules)
    if family is not None:
        return RoleFamilyMatch(family, family.value, "title")
    if opening is not None:
        family = _first_match(opening, rules)
        if family is not None:
            return RoleFamilyMatch(family, family.value, "description")
    return None


def classify_role_family(title: str, description: str | None = None) -> RoleFamilyMatch:
    """Classify a posting; `other` when no rule matches (never a guess, FR-21)."""
    clean_title = " ".join(title.split())
    opening = None
    if description and _GENERIC_TITLE.search(clean_title):
        squeezed = " ".join(description[: DESCRIPTION_FALLBACK_CHARS * 2].split())
        opening = squeezed[:DESCRIPTION_FALLBACK_CHARS]
    for rules in _TIERS:
        match = _classify_with(rules, clean_title, opening)
        if match is not None:
            return match
    return RoleFamilyMatch(RoleFamily.OTHER, None, "none")
