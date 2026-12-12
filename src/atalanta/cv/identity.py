"""Identity extraction from the top of a CV (FR-5, C26). Local only, display only, never scored.

Name, email, phone, address, postcode and LinkedIn URL are read from the preamble (the lines
before the first section heading) and nowhere else, so a referee's contact details further down
cannot become the candidate's. The result is an `Identity`, which no `ScoringView` has a field
for. Nothing is inferred: a value that is not plainly there stays None.
"""

from __future__ import annotations

import re
from typing import Final

from atalanta.profile.models import Identity

_EMAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE: Final = re.compile(r"(?<![\w+])(?:\+44\s?\(?0?\)?\s?|0)\d(?:[\s-]?\d){8,10}(?!\d)")
_POSTCODE: Final = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")
_LINKEDIN: Final = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[\w%-]+", re.IGNORECASE)
_NAME_WORD: Final = re.compile(r"^[A-Z][a-z]*(?:['’-][A-Z]?[a-z]+)*\.?$")
_MAX_NAME_WORDS: Final = 4
_STREET: Final = re.compile(r"^\d{1,4}[A-Za-z]?\s+\S+")


def _first(pattern: re.Pattern[str], lines: list[str]) -> str | None:
    for line in lines:
        if match := pattern.search(line):
            return match.group(0).strip()
    return None


def _name(lines: list[str]) -> str | None:
    for line in lines:
        words = line.split()
        plausible = 2 <= len(words) <= _MAX_NAME_WORDS and all(_NAME_WORD.match(w) for w in words)
        if plausible and not any(c.isdigit() or c in "@:/" for c in line):
            return line.strip()
    return None


def _address(lines: list[str], postcode: str | None) -> str | None:
    for line in lines:
        if "@" in line or "linkedin" in line.lower():
            continue
        if (postcode and postcode in line) or _STREET.match(line):
            cleaned = line.replace(postcode, "") if postcode else line
            return cleaned.strip(" ,;|") or None
    return None


def extract_identity(text: str, preamble: tuple[int, int]) -> Identity:
    """Identity from `text[preamble]`; every field is None when it is not plainly present."""
    lines = [line.strip() for line in text[preamble[0] : preamble[1]].split("\n") if line.strip()]
    postcode = _first(_POSTCODE, lines)
    phone = _first(_PHONE, lines)
    return Identity(
        name=_name(lines),
        email=_first(_EMAIL, lines),
        phone=re.sub(r"\s+", " ", phone) if phone else None,
        address=_address(lines, postcode),
        postcode=postcode,
        linkedin=_first(_LINKEDIN, lines),
    )
