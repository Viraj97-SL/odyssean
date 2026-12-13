"""Identity extraction from the top of a CV (FR-5, C26). Local only, display only, never scored.

Name, email, phone, address, postcode and LinkedIn URL are read from the preamble (the lines
before the first section heading) and nowhere else, so a referee's contact details further down
cannot become the candidate's. The result is an `Identity`, which no `ScoringView` has a field
for. Nothing is inferred: a value that is not plainly there stays None.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from odyssean.cv.contact import (
    EMAIL,
    LINKEDIN,
    PHONE,
    POSTCODE,
    lift_contact_lines,
    unwrap_lines,
)
from odyssean.cv.sections import HEADING_ALIASES
from odyssean.cv.titles import TITLE_MODIFIERS, TITLE_NOUNS
from odyssean.profile.models import Identity

_NAME_WORD: Final = re.compile(
    r"^(?:[A-Z][a-z]*(?:['’-][A-Z]?[a-z]+)*|[A-Z]{2,}(?:['’-][A-Z]{2,})*)\.?$"
)  # `Ada`, `O'Brien`, and a name set in capitals (`ADA`)
_HONORIFICS: Final = frozenset(
    {"dr", "mr", "mrs", "ms", "miss", "mx", "prof", "professor", "sir", "dame"}
)
_CREDENTIALS: Final = frozenset(
    {"msc", "bsc", "phd", "dphil", "mba", "meng", "beng", "ma", "ba", "mphil", "mres", "pgce",
     "ceng", "cfa", "acca", "frsa", "mbcs", "mieee", "cphr"}
)  # fmt: skip
_TITLE_WORDS: Final = TITLE_NOUNS | TITLE_MODIFIERS
_NOT_NAMES: Final = frozenset(
    {"curriculum vitae", "resume", "cv", "contact details", "personal details", "contact"}
)  # document titles: a short capitalised line that is no one's name
_MAX_NAME_WORDS: Final = 4
PRONOUN_SUFFIX: Final = (
    r"(?:[ \t]*[(\[][ \t]*(?:she|he|they|it|ze|xe)"
    r"(?:[ \t]*/[ \t]*[a-z]+){1,2}[ \t]*[)\]])"
)
_TRAILING_PRONOUNS: Final = re.compile(f"{PRONOUN_SUFFIX}$", re.IGNORECASE)
_STREET: Final = re.compile(r"^\d{1,4}[A-Za-z]?\s+\S+")


def _first(pattern: re.Pattern[str], lines: list[str]) -> str | None:
    for line in lines:
        if match := pattern.search(line):
            return match.group(0).strip()
    return None


def _strip_decoration(line: str) -> str:
    """The line without a leading honorific (`Dr`), trailing credentials (`, MSc`, `PhD`) and
    trailing pronouns (`(she/her)`, a protected attribute that is no part of the name)."""
    words = _TRAILING_PRONOUNS.sub("", line.strip()).split()
    while words and words[0].rstrip(".").casefold() in _HONORIFICS:
        words.pop(0)
    while words and words[-1].strip(",.").casefold() in _CREDENTIALS:
        words.pop()
    if words:
        words[-1] = words[-1].rstrip(",")
    return " ".join(words)


def _is_name(line: str) -> bool:
    words = line.split()
    plausible = 2 <= len(words) <= _MAX_NAME_WORDS and all(_NAME_WORD.match(w) for w in words)
    fused = any(word.casefold() in HEADING_ALIASES for word in words)  # a name + a heading
    titled = any(word.casefold().rstrip(".") in _TITLE_WORDS for word in words)  # a job title
    return (
        plausible
        and not fused
        and not titled
        and line.casefold() not in _NOT_NAMES
        and not any(c.isdigit() or c in "@:/" for c in line)
    )


def _is_name_word(line: str) -> bool:
    return len(line.split()) == 1 and _NAME_WORD.match(line) is not None


def _name(lines: list[str]) -> str | None:
    """The first line that reads as a name; two single-word lines in a row (a first name, then a
    surname, set apart by size) are joined."""
    cleaned = [_strip_decoration(line) for line in lines]
    for index, line in enumerate(cleaned):
        if _is_name(line):
            return line
        following = cleaned[index + 1] if index + 1 < len(cleaned) else ""
        joined = f"{line} {following}"
        if _is_name_word(line) and _is_name_word(following) and _is_name(joined):
            return joined
    return None


def has_contact_details(text: str) -> bool:
    """True when `text` holds an email, a phone number or a postcode."""
    return any(p.search(text) for p in (EMAIL, PHONE, POSTCODE))


def name_in_header(text: str, preamble: tuple[int, int]) -> str | None:
    """The candidate's name from the header lines, or None.

    Stricter than `extract_identity`: the CV must also carry contact details, in the header or
    (a footer, a sidebar read last) further down, so a job title at the top of a CV is never read
    as a name (used by the redactor, FR-8)."""
    header = text[preamble[0] : preamble[1]]
    if not has_contact_details(header) and not lift_contact_lines(text, preamble).lines:
        return None
    return _name([line.strip() for line in header.split("\n") if line.strip()])


def _address(lines: list[str], postcode: str | None) -> str | None:
    for line in lines:
        if "@" in line or "linkedin" in line.lower():
            continue
        if (postcode and postcode in line) or _STREET.match(line):
            cleaned = line.replace(postcode, "") if postcode else line
            return cleaned.strip(" ,;|") or None
    return None


def _contact_fields(lines: list[str]) -> dict[str, str | None]:
    postcode = _first(POSTCODE, lines)
    phone = _first(PHONE, lines)
    return {
        "email": _first(EMAIL, lines),
        "phone": re.sub(r"\s+", " ", phone) if phone else None,
        "address": _address(lines, postcode),
        "postcode": postcode,
        "linkedin": _first(LINKEDIN, lines),
    }


def extract_identity(
    text: str, preamble: tuple[int, int], stray_lines: Sequence[str] = ()
) -> Identity:
    """Identity from `text[preamble]`; every field is None when it is not plainly present.

    `stray_lines` are contact lines found away from the header (`cv.contact`); they fill only
    the contact fields the header left empty, and never the name."""
    raw = [line.strip() for line in text[preamble[0] : preamble[1]].split("\n") if line.strip()]
    lines = unwrap_lines(raw)
    header = _contact_fields(lines)
    stray = _contact_fields(unwrap_lines([line.strip() for line in stray_lines]))
    merged = {key: header[key] or stray[key] for key in header}
    return Identity(name=_name(lines), **merged)
