"""Drop protected attributes at parse time (FR-5, T-37, C26). Line based, deterministic.

A line that states a photo, date of birth, age, marital status, gender, pronouns, nationality or
ethnicity is blanked: its characters become spaces, so every other offset in the text stays valid,
and the drop is counted by kind (`ParseReport.protected_dropped`). Referee sections are removed by
`cv.sections`. Right-to-work and visa statements are blanked too and never inferred: nothing
here or in the extractors sets `user_facts`, so the user enters them (SPEC-003 reads them).

Only labelled statements and a few standalone words are matched, so ordinary prose ("Led a team of
29 engineers", "Single-page application") is kept. A line that mixes a protected label with other
content is dropped whole: losing a skills fragment is cheaper than leaking an attribute.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Final

_FLAGS: Final = re.IGNORECASE
_LABEL_END: Final = r"\s*[:\-–]\s*\S"
_PATTERNS: Final[dict[str, re.Pattern[str]]] = {
    "photo": re.compile(r"^\s*\[?\s*(?:photo(?:graph)?)\s*\]?\s*(?:[:\-].*)?$", _FLAGS),
    "date_of_birth": re.compile(
        r"^\s*(?:date\s+of\s+birth|d\.?\s?o\.?\s?b\.?|born(?:\s+on)?)\b\s*[:\-\u2013\u2014.]?\s*\d",
        _FLAGS,
    ),
    "age": re.compile(
        rf"^\s*age{_LABEL_END}|^\s*aged\s+\d{{1,2}}\b|^\s*\d{{1,2}}\s+years?\s+old\b", _FLAGS
    ),
    "marital_status": re.compile(
        r"^\s*(?:marital\s+status|relationship\s+status)\b"
        r"|^\s*(?:single|married|divorced|widowed|separated|civil\s+partnership)\s*$",
        _FLAGS,
    ),
    "gender": re.compile(
        rf"^\s*(?:gender|sex|pronouns?){_LABEL_END}"
        r"|^\s*(?:she|he|they|it|ze|xe)\s*/\s*[a-z]+(?:\s*/\s*[a-z]+)?\s*$",  # `she/her` alone
        _FLAGS,
    ),
    "nationality": re.compile(
        rf"^\s*(?:nationality|citizenship|national\s+origin){_LABEL_END}"
        r"|^\s*[a-z]+\s+(?:national|citizen)\s*$",
        _FLAGS,
    ),
    "ethnicity": re.compile(rf"^\s*(?:ethnicity|ethnic\s+origin|race){_LABEL_END}", _FLAGS),
    "right_to_work": re.compile(
        r"^\s*(?:(?:i\s+(?:have|hold)\s+(?:the\s+|a\s+)?)?(?:full\s+)?right\s+to\s+work"
        r"|work\s+(?:permit|authori[sz]ation)|visa\s+status"
        r"|eligible\s+to\s+work|immigration\s+status)\b",
        _FLAGS,
    ),
    "personal_details_heading": re.compile(
        r"^\s*personal\s+(?:details|information|data)\s*:?\s*$", _FLAGS
    ),
}


@dataclass(frozen=True)
class ProtectedDrop:
    """The text with protected lines blanked (same length) and what was dropped, by kind."""

    text: str
    counts: dict[str, int]


def _kind(line: str) -> str | None:
    return next((kind for kind, pattern in _PATTERNS.items() if pattern.search(line)), None)


def drop_protected(text: str) -> ProtectedDrop:
    """Blank every protected-attribute line; offsets of all other text are unchanged."""
    counts: Counter[str] = Counter()
    kept: list[str] = []
    for line in text.split("\n"):
        kind = _kind(line)
        if kind is None:
            kept.append(line)
            continue
        counts[kind] += 1
        kept.append(" " * len(line))
    return ProtectedDrop("\n".join(kept), dict(counts))
