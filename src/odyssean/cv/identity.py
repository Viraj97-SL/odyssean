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
from odyssean.cv.hooks import active_hooks
from odyssean.cv.sections import HEADING_ALIASES
from odyssean.cv.titles import TITLE_MODIFIERS, TITLE_NOUNS, is_title_like
from odyssean.profile.models import Identity

_NAME_JOINERS: Final = "'’-"  # `O'Neill`, `Okonkwo-Reyes`
_NAME_PARTICLES: Final = frozenset(
    {
        "van",
        "von",
        "de",
        "der",
        "den",
        "del",
        "della",
        "di",
        "da",
        "dos",
        "du",
        "le",
        "la",
        "bin",
        "ibn",
        "al",
        "el",
        "ten",
        "ter",
        "st",
    }
)  # lower-case in the middle of a name (`Jan van der Berg`)
_HONORIFICS: Final = frozenset(
    {"dr", "mr", "mrs", "ms", "miss", "mx", "prof", "professor", "sir", "dame"}
)
_CREDENTIALS: Final = frozenset(
    {"msc", "bsc", "phd", "dphil", "mba", "meng", "beng", "ma", "ba", "mphil", "mres", "pgce",
     "ceng", "cfa", "acca", "frsa", "mbcs", "mieee", "cphr"}
)  # fmt: skip
_TITLE_WORDS: Final = TITLE_NOUNS | TITLE_MODIFIERS
_NOT_NAMES: Final = frozenset(
    {
        "curriculum vitae",
        "resume",
        "r\u00e9sum\u00e9",
        "cv",
        "contact details",
        "personal details",
        "contact",
    }
)  # document titles: a short capitalised line that is no one's name
_TITLE_PREFIX: Final = re.compile(  # `Curriculum Vitae of ...`, `CV: ...`, `Name: ...`
    r"^(?:(?:curriculum\s+vitae|c\.?v\.?|r[e\u00e9]sum[e\u00e9])(?![^\W\d_])"
    r"(?:\s*[:\-\u2013\u2014]|\s+(?:of|for)\b)?|(?:full\s+)?name\s*:)\s*",
    re.IGNORECASE,
)
_ADDRESS_LABEL: Final = re.compile(r"^(?:home\s+)?address\s*[:\-\u2013]\s*", re.IGNORECASE)
_MAX_NAME_WORDS: Final = 5
_PLACE_WORDS: Final = frozenset(
    {
        "london",
        "manchester",
        "birmingham",
        "leeds",
        "glasgow",
        "edinburgh",
        "bristol",
        "liverpool",
        "sheffield",
        "cardiff",
        "belfast",
        "cambridge",
        "oxford",
        "newcastle",
        "nottingham",
        "uk",
        "england",
        "scotland",
        "wales",
        "ireland",
        "remote",
    }
)  # a single word under a name that is a place, not the end of the name
_SHORT_CAPS: Final = 3  # `UK`, `USA`: an upper-case token this short is no surname
_SEPARATORS: Final = (" | ", " — ", " – ")  # `Name | Job title`
PRONOUN_SUFFIX: Final = (
    r"(?:[ \t]*[(\[][ \t]*(?:she|he|they|it|ze|xe)"
    r"(?:[ \t]*/[ \t]*[a-z]+){1,2}[ \t]*[)\]])"
)
PRONOUN_LINE: Final = re.compile(
    r"^[ \t]*(?:she|he|they|it|ze|xe)[ \t]*/[ \t]*[a-z]+(?:[ \t]*/[ \t]*[a-z]+)?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)  # `she/her` alone on a line
_TRAILING_PRONOUNS: Final = re.compile(f"{PRONOUN_SUFFIX}$", re.IGNORECASE)
_STREET: Final = re.compile(r"^\d{1,4}[A-Za-z]?\s+\S+")


def _is_name_word(word: str) -> bool:
    """A capitalised word of letters, Unicode-aware: `Ada`, `Zoë`, `Łukasz`, `O'Neill`,
    `Okonkwo-Reyes`, `McDonald`, a name set in capitals (`ADA`), or a lower-case particle."""
    bare = word.rstrip(".")
    if bare in _NAME_PARTICLES:
        return True
    parts = re.split(f"[{_NAME_JOINERS}]", bare)
    return bool(bare) and all(part.isalpha() and part[0].isupper() for part in parts)


def _first(pattern: re.Pattern[str], lines: list[str]) -> str | None:
    for line in lines:
        if match := pattern.search(line):
            return match.group(0).strip()
    return None


def _strip_decoration(line: str) -> str:
    """The line without a document title or `Name:` label in front, a leading honorific
    (`Dr`), trailing credentials (`, MSc`, `PhD`) and
    trailing pronouns (`(she/her)`, a protected attribute that is no part of the name)."""
    words = _TRAILING_PRONOUNS.sub("", _TITLE_PREFIX.sub("", line.strip())).split()
    while words and words[0].rstrip(".").casefold() in _HONORIFICS:
        words.pop(0)
    while words and words[-1].strip(",.").casefold() in _CREDENTIALS:
        words.pop()
    if words:
        words[-1] = words[-1].rstrip(",")
    return " ".join(words)


def _is_name(line: str) -> bool:
    words = line.split()
    plausible = 2 <= len(words) <= _MAX_NAME_WORDS and all(_is_name_word(w) for w in words)
    fused = any(word.casefold() in HEADING_ALIASES for word in words)  # a name + a heading
    titled = any(word.casefold().rstrip(".") in _TITLE_WORDS for word in words)  # a job title
    return (
        plausible
        and words[0] not in _NAME_PARTICLES
        and not fused
        and not titled
        and line.casefold() not in _NOT_NAMES
        and not any(c.isdigit() or c in "@:/" for c in line)
    )


def _surname_first(line: str) -> str | None:
    """`Surname, Forename [Middle]` as `Forename [Middle] Surname`; None if it is no such line.

    The surname must be one token, and no word may be a place or a short capital token
    (`Leeds, UK`)."""
    surname, comma, forenames = line.partition(",")
    if not comma or "," in forenames or len(surname.split()) != 1:
        return None
    given = forenames.split()
    words = [surname.strip(), *given]
    short_caps = any(w.isupper() and len(w) <= _SHORT_CAPS for w in words)
    if not 1 <= len(given) <= 2 or short_caps or any(w.casefold() in _PLACE_WORDS for w in words):
        return None
    flipped = " ".join([*given, surname.strip()])
    return flipped if _is_name(flipped) else None


def _before_separator(line: str) -> str | None:
    """The name of `Name | Job title`: the part before the bar, when a job title follows."""
    for separator in _SEPARATORS:
        head, found, tail = line.partition(separator)
        if found and is_title_like(tail) and _is_name(head.strip()):
            return head.strip()
    return None


def _line_name(line: str) -> str | None:
    if _is_name(line):
        return line
    return _before_separator(line) or _surname_first(line)


def _is_single_name_line(line: str) -> bool:
    return len(line.split()) == 1 and _is_name_word(line) and line not in _NAME_PARTICLES


def _extends_name(following: str, joined: str) -> bool:
    """True when `following` is a single surname word that completes a two-word name line."""
    return (
        _is_single_name_line(following)
        and following.casefold() not in _PLACE_WORDS
        and _is_name(joined)
    )


def _name(lines: list[str]) -> str | None:
    """The first line that reads as a name. A name set over two lines is joined: one word on each
    (a first name, then a surname, set apart by size), or a two-word line and a one-word line."""
    cleaned = [_strip_decoration(line) for line in lines]
    for index, line in enumerate(cleaned):
        following = cleaned[index + 1] if index + 1 < len(cleaned) else ""
        joined = f"{line} {following}"
        if _is_single_name_line(line) and _is_single_name_line(following) and _is_name(joined):
            return joined
        found = _line_name(line)
        if found is None:
            continue
        return joined if found == line and _extends_name(following, joined) else found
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
            return _ADDRESS_LABEL.sub("", cleaned.strip(" ,;|")).strip(" ,;|") or None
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
    name = _name(lines)
    hooks = active_hooks()
    if hooks is not None:
        name = hooks.header_name(lines, name)  # opt-in name model (EXP-018)
    return Identity(name=name, **merged)
