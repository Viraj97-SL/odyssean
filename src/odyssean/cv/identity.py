"""Identity extraction from the top of a CV (FR-5, C26). Local only, display only, never scored.

Name, email, phone, address, postcode and LinkedIn URL are read from the preamble (the lines
before the first section heading) and nowhere else, so a referee's contact details further down
cannot become the candidate's. The result is an `Identity`, which no `ScoringView` has a field
for. Nothing is inferred: a value that is not plainly there stays None.
"""

from __future__ import annotations

import re
from typing import Final

from odyssean.cv.sections import HEADING_ALIASES
from odyssean.profile.models import Identity

_EMAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE: Final = re.compile(r"(?<![\w+])(?:\+44\s?\(?0?\)?\s?|0)\d(?:[\s-]?\d){8,10}(?!\d)")
_POSTCODE: Final = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")
_LINKEDIN: Final = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[\w%-]+", re.IGNORECASE)
_NAME_WORD: Final = re.compile(r"^[A-Z][a-z]*(?:['’-][A-Z]?[a-z]+)*\.?$")
_MAX_NAME_WORDS: Final = 4
_STREET: Final = re.compile(r"^\d{1,4}[A-Za-z]?\s+\S+")
_WRAPPING: Final = (_PHONE, _POSTCODE)  # values that may break across a line in a narrow column
_URL_JOIN_MARKS: Final = "-/._%"


def _first(pattern: re.Pattern[str], lines: list[str]) -> str | None:
    for line in lines:
        if match := pattern.search(line):
            return match.group(0).strip()
    return None


def _is_name(line: str) -> bool:
    words = line.split()
    plausible = 2 <= len(words) <= _MAX_NAME_WORDS and all(_NAME_WORD.match(w) for w in words)
    fused = any(word.casefold() in HEADING_ALIASES for word in words)  # a name + a heading
    return plausible and not fused and not any(c.isdigit() or c in "@:/" for c in line)


def _name(lines: list[str]) -> str | None:
    return next((line.strip() for line in lines if _is_name(line)), None)


def has_contact_details(text: str) -> bool:
    """True when `text` holds an email, a phone number or a postcode."""
    return any(p.search(text) for p in (_EMAIL, _PHONE, _POSTCODE))


def name_in_header(text: str, preamble: tuple[int, int]) -> str | None:
    """The candidate's name from the header lines, or None.

    Stricter than `extract_identity`: the header must also carry contact details, so a job
    title at the top of a CV is never read as a name (used by the redactor, FR-8)."""
    header = text[preamble[0] : preamble[1]]
    if not has_contact_details(header):
        return None
    return _name([line.strip() for line in header.split("\n") if line.strip()])


def _wrapped_value(first: str, second: str) -> bool:
    """True when a phone number or postcode only matches once the two lines are joined."""
    joined = f"{first} {second}"
    return any(
        m.start() < len(first) < m.end()
        for pattern in _WRAPPING
        if not pattern.search(first) and not pattern.search(second)  # neither has a whole one
        for m in pattern.finditer(joined)
    )


def _wrapped_url(first: str, second: str) -> bool:
    """True when a LinkedIn URL broke at a hyphen or slash: `.../in/some` then `-name`."""
    if "linkedin.com/in/" not in first.lower() or len(second.split()) != 1:
        return False
    return first.endswith(tuple(_URL_JOIN_MARKS)) or second.startswith(tuple(_URL_JOIN_MARKS))


def unwrap_lines(lines: list[str]) -> list[str]:
    """Join the lines of a value that a narrow column wrapped (phone, postcode, LinkedIn URL)."""
    merged: list[str] = []
    for line in lines:
        if merged and _wrapped_value(merged[-1], line):
            merged[-1] = f"{merged[-1]} {line}"
        elif merged and _wrapped_url(merged[-1], line):
            merged[-1] = f"{merged[-1]}{line}"
        else:
            merged.append(line)
    return merged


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
    raw = [line.strip() for line in text[preamble[0] : preamble[1]].split("\n") if line.strip()]
    lines = unwrap_lines(raw)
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
