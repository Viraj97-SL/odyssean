"""Job-title and organisation evidence for role headers (FR-3, EXP-009 round 2).

A role header holds two things, a job title and an employer, in either order. Telling them apart
from one organisation keyword list failed on `Employer | Title` headers and on titles that contain
an organisation word (`Systems Administrator`). The evidence used here is a job-title lexicon (the
head nouns of titles, no employer is named `Engineer`), and organisation markers in two strengths:
a legal form or institution word is strong, a trading word (`Labs`, `Systems`, `Group`) is weak and
a job title that holds one is still a title. Offline, no model, no per-template rule.
"""

from __future__ import annotations

import re
from typing import Final

TITLE_NOUNS: Final = frozenset(
    {"engineer", "developer", "scientist", "analyst", "manager", "architect", "consultant",
     "researcher", "director", "specialist", "officer", "lead", "head", "intern", "administrator",
     "designer", "programmer", "technician", "statistician", "associate", "assistant",
     "executive", "president", "principal", "apprentice", "freelancer", "contractor",
     "advisor", "adviser", "coordinator", "tutor", "lecturer", "fellow", "technologist",
     "strategist", "supervisor", "operator", "tester", "writer", "editor", "clerk", "producer",
     "instructor", "trainee", "teacher", "scholar", "postdoc", "founder", "cofounder", "owner",
     "mentor", "auditor", "planner", "controller", "chief", "cto", "ceo", "coo"}
)  # fmt: skip
TITLE_MODIFIERS: Final = frozenset(
    {"senior", "junior", "graduate", "student", "engineering", "science", "analytics"}
)  # on their own they say little (`Engineering Ltd`), but a name line with one is not a name
STRONG_ORGANISATION: Final = re.compile(
    r"\b(?:ltd|limited|plc|inc|llc|llp|gmbh|corp|corporation|university|college|institute"
    r"|academy|council|nhs|trust|foundation|bank|holdings|laboratory|laboratories)\b\.?",
    re.IGNORECASE,
)
WEAK_ORGANISATION: Final = re.compile(
    r"\b(?:group|labs|technologies|solutions|systems|partners|consulting|company|co|studios?"
    r"|associates|services|ventures|industries)\b\.?",
    re.IGNORECASE,
)
_WORD: Final = re.compile(r"[A-Za-z]+")
_STRONG: Final = 2
_WEAK: Final = 1


def is_title_like(text: str) -> bool:
    """True when `text` holds a job-title head noun (`Data Scientist`, `Systems Administrator`)."""
    return any(word.casefold() in TITLE_NOUNS for word in _WORD.findall(text))


def organisation_strength(text: str) -> int:
    """2 for a legal form or institution word, 1 for a trading word, 0 for neither."""
    if STRONG_ORGANISATION.search(text):
        return _STRONG
    return _WEAK if WEAK_ORGANISATION.search(text) else 0


def title_comes_first(first: str, second: str) -> bool | None:
    """True for `Title, Employer`, False for `Employer, Title`, None when the evidence ties.

    A title word decides first, since employers are rarely named after a job; the strength of an
    organisation marker breaks a tie."""
    in_first, in_second = is_title_like(first), is_title_like(second)
    if in_first != in_second:
        return in_first
    org_first, org_second = organisation_strength(first), organisation_strength(second)
    if org_first != org_second:
        return org_first < org_second
    return None
