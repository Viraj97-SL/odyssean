"""Contact details that sit away from the CV header (FR-5, EXP-009 held-out evaluation).

A footer, or a sidebar that is read after the body, puts the email, phone number, address and
LinkedIn URL after the last heading, where the section parsers would read them as skills or role
text. `lift_contact_lines` finds those lines, blanks them (same length, so every other offset
stays valid, like `cv.protected`) and returns them for the identity extractor, which only uses
them for fields the header did not give. A line counts only when it holds an email, a phone
number, a LinkedIn URL or a postcode and little else, and referee sections are never touched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from odyssean.cv.sections import referee_ranges

EMAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE: Final = re.compile(  # +44, 0044 or a leading 0; `(0)` and a bracketed area code allowed
    r"(?<![\w+])(?:(?:\+|00)44\s?\(?0?\)?\s?|\(?0)\d(?:\)?[\s-]?\d){8,10}(?!\d)"
)
POSTCODE: Final = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")
LINKEDIN: Final = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[\w%-]+", re.IGNORECASE)
_NI_NUMBER: Final = re.compile(r"\b[A-Z]{2}(?:\s?\d{2}){3}\s?[A-D]\b")
_LABELS: Final = re.compile(
    r"\b(?:e-?mail|tel(?:ephone)?|phone|mobile|mob|linkedin|address|national\s+insurance"
    r"(?:\s+number)?|ni\s+number|nino)\b",
    re.IGNORECASE,
)
_STRONG: Final = (EMAIL, PHONE, POSTCODE, LINKEDIN, _NI_NUMBER)
MAX_LEFTOVER_WORDS: Final = 4  # the street and city that share a line with a postcode


_WRAPPING: Final = (PHONE, POSTCODE)  # values that may break across a line in a narrow column
_URL_JOIN_MARKS: Final = "-/._%"
_URL_TAIL: Final = re.compile(r"^[a-z0-9%._-]+$")  # the rest of a slug that broke mid-word


def wrapped_value(first: str, second: str) -> bool:
    """True when a phone number or postcode only matches once the two lines are joined."""
    joined = f"{first} {second}"
    return any(
        m.start() < len(first) < m.end()
        for pattern in _WRAPPING
        if not pattern.search(first) and not pattern.search(second)  # neither has a whole one
        for m in pattern.finditer(joined)
    )


def wrapped_url(first: str, second: str) -> bool:
    """True when a LinkedIn URL broke across lines: at a hyphen or slash (`.../in/some` then
    `-name`), or inside a word (`.../in/synthetic-tobia` then `s-ferncombe`, lower case)."""
    if "linkedin.com/in/" not in first.lower() or len(second.split()) != 1:
        return False
    marks = tuple(_URL_JOIN_MARKS)
    return first.endswith(marks) or second.startswith(marks) or _URL_TAIL.match(second) is not None


def unwrap_lines(lines: list[str]) -> list[str]:
    """Join the lines of a value that a narrow column wrapped (phone, postcode, LinkedIn URL)."""
    merged: list[str] = []
    for line in lines:
        if merged and wrapped_value(merged[-1], line):
            merged[-1] = f"{merged[-1]} {line}"
        elif merged and wrapped_url(merged[-1], line):
            merged[-1] = f"{merged[-1]}{line}"
        else:
            merged.append(line)
    return merged


@dataclass(frozen=True)
class LiftedContact:
    """The text with stray contact lines blanked, and those lines as they were."""

    text: str
    lines: tuple[str, ...]


def is_contact_line(line: str) -> bool:
    """True when the line is made of contact details: a strong token and at most a few words."""
    if not any(pattern.search(line) for pattern in _STRONG):
        return False
    rest = line
    for pattern in (*_STRONG, _NI_NUMBER, _LABELS):
        rest = pattern.sub(" ", rest)
    return len(re.findall(r"[A-Za-z0-9]+", rest)) <= MAX_LEFTOVER_WORDS


def _inside(position: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in ranges)


def _continues(previous: str | None, line: str) -> bool:
    """True when `line` is the rest of a phone number, postcode or URL that wrapped off the
    contact line before it."""
    return previous is not None and (wrapped_value(previous, line) or wrapped_url(previous, line))


def lift_contact_lines(text: str, preamble: tuple[int, int]) -> LiftedContact:
    """Blank every contact line outside the header and the referee sections; return them."""
    skip = [preamble, *referee_ranges(text)]
    kept: list[str] = []
    lifted: list[str] = []
    position = 0
    last: str | None = None  # the contact line just before this one, if there was one
    for line in text.split("\n"):
        stripped = line.strip()
        take = bool(stripped) and not _inside(position, skip)
        take = take and (is_contact_line(stripped) or _continues(last, stripped))
        if take:
            lifted.append(stripped)
        kept.append(" " * len(line) if take else line)
        last = stripped if take else None
        position += len(line) + 1
    return LiftedContact("\n".join(kept), tuple(lifted))
