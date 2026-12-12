"""Seniority classifier (FR-22): title rules first, then description cues.

Order inside the title is most-specific-first (ported from v0.x, widened): intern, lead_plus,
senior, junior, mid. A title cue is never overridden by the description. Description rules
look for explicit level words and for years of experience (the largest minimum stated):
0 to 1 junior, 2 to 4 mid, 5 or more senior.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from odyssean.domain.job import Seniority

_FLAGS = re.IGNORECASE
_MANAGER_DOMAIN = (
    r"(?:engineering|data\s+science|science|research|machine\s+learning|ml|ai|data|analytics)"
)

_TITLE_RULES: Final[tuple[tuple[Seniority, re.Pattern[str]], ...]] = tuple(
    (level, re.compile(pattern, _FLAGS))
    for level, pattern in (
        (
            Seniority.INTERN,
            r"\bintern(?:ship)?s?\b|\bplacement\b|\bapprentice(?:ship)?\b|\bworking\s+student\b"
            r"|\bco-?op\b|\byear\s+in\s+industry\b|\bsandwich\s+year\b",
        ),
        (
            Seniority.LEAD_PLUS,
            r"\bprincipal\b|\bstaff\b|\blead\b(?!\s+gen)|\bhead\s+of\b|\bdirector\b|\bvp\b"
            r"|\bvice\s+president\b|\bchief\b|\bdistinguished\b|\bfellow\s+engineer\b"
            rf"|\b{_MANAGER_DOMAIN}\s+manager\b",
        ),
        (Seniority.SENIOR, r"\bsenior\b|\bsr\b\.?|\bsnr\b\.?|\bsenior-level\b"),
        (
            Seniority.JUNIOR,
            r"\bjunior\b|\bjr\b\.?|\bjnr\b\.?|\bgraduate\b|\bentry[\s-]*level\b|\bearly\s+career\b"
            r"|\btrainee\b",
        ),
        (Seniority.MID, r"\bmid[\s-]*level\b|\bintermediate\b"),
    )
)
_LEVEL_NUMERAL = re.compile(
    r"\b(?i:engineer|scientist|developer|analyst|researcher)\s+(I{1,3}|IV|V)\b"
)
_NUMERAL_LEVELS: Final = {
    "I": Seniority.JUNIOR,
    "II": Seniority.MID,
    "III": Seniority.SENIOR,
    "IV": Seniority.LEAD_PLUS,
    "V": Seniority.LEAD_PLUS,
}
_DESCRIPTION_RULES: Final[tuple[tuple[Seniority, re.Pattern[str]], ...]] = (
    (Seniority.INTERN, re.compile(r"\binternship\b|\bwork\s+placement\b", _FLAGS)),
    (
        Seniority.JUNIOR,
        re.compile(r"\bentry[\s-]*level\b|\brecent\s+graduates?\b|\bgraduate\s+scheme\b", _FLAGS),
    ),
    (
        Seniority.SENIOR,
        re.compile(r"\bsenior[\s-]*level\b|\bsenior\s+(?:engineer|scientist)\b", _FLAGS),
    ),
)
_YEARS = re.compile(
    r"(\d{1,2})\s*(?:(?:-|\u2013|to)\s*\d{1,2})?\s*\+?\s*(?:years?|yrs?)\b[^.\n]{0,40}?\bexperience\b",
    _FLAGS,
)
_SENIOR_YEARS: Final = 5
_MID_YEARS: Final = 2
_MAX_SCAN_CHARS: Final = 20_000


@dataclass(frozen=True)
class SeniorityMatch:
    """The level, the rule that produced it (None for unknown) and where it matched."""

    level: Seniority
    rule: str | None
    source: Literal["title", "description", "none"]


def _from_title(title: str) -> SeniorityMatch | None:
    for level, pattern in _TITLE_RULES:
        if pattern.search(title):
            return SeniorityMatch(level, level.value, "title")
    numeral = _LEVEL_NUMERAL.search(title)
    if numeral:
        level = _NUMERAL_LEVELS[numeral.group(1)]
        return SeniorityMatch(level, "level_numeral", "title")
    return None


def _years_level(years: int) -> Seniority:
    if years >= _SENIOR_YEARS:
        return Seniority.SENIOR
    return Seniority.MID if years >= _MID_YEARS else Seniority.JUNIOR


def _from_description(description: str) -> SeniorityMatch | None:
    text = description[:_MAX_SCAN_CHARS]
    for level, pattern in _DESCRIPTION_RULES:
        if pattern.search(text):
            return SeniorityMatch(level, level.value, "description")
    minimums = [int(m.group(1)) for m in _YEARS.finditer(text)]
    if minimums:
        return SeniorityMatch(_years_level(max(minimums)), "years", "description")
    return None


def classify_seniority(title: str, description: str | None = None) -> SeniorityMatch:
    """Classify seniority from the title, falling back to the description."""
    clean_title = " ".join(title.split())
    match = _from_title(clean_title)
    if match is None and description:
        match = _from_description(description)
    return match or SeniorityMatch(Seniority.UNKNOWN, None, "none")
