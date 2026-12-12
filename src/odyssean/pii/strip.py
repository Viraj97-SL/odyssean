"""PII strip A (FR-15): emails (including obfuscated), phone numbers, personal-profile URLs and
social handles.

Deterministic regular expressions only: no LLM, no network, no randomness. Every quantifier is
bounded so hostile input cannot cause catastrophic backtracking (NFR-2). Matches are replaced
by neutral tokens; only counts per category are reported, never the removed values.

Known trade-off: the rules prefer removing too much over leaking (for example a sentence-final
full stop after a profile URL goes with it, and "Telegram: apply" loses "apply").
Recruiter and poster names are handled by strip B (names.py, T22).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

PII_TOKENS: Final[dict[str, str]] = {
    "email": "[email]",
    "phone": "[phone]",
    "profile_url": "[profile-url]",
    "handle": "[handle]",
    "name": "[name]",  # strip B (names.py)
}
_MAX_PASSES: Final = 5  # re-run until stable so that stripping is idempotent

_LOCAL = r"[\w.%+-]{1,64}"
_LABEL = r"[A-Za-z0-9-]{1,63}"
_TLD = r"[A-Za-z]{2,24}"
_OPEN, _CLOSE = r"[\[({<]", r"[\])}>]"
_WORD_DOT = rf"(?:\s*{_OPEN}\s*dot\s*{_CLOSE}\s*|\s+dot\s+)"
_ANY_DOT = rf"(?:{_WORD_DOT}|\s*{_OPEN}\s*\.\s*{_CLOSE}\s*|\.)"
_AT_WORD_START = r"(?<![\w.%+-])"

_EMAIL = re.compile(rf"{_AT_WORD_START}{_LOCAL}@{_LABEL}(?:\.{_LABEL})*\.{_TLD}")
_EMAIL_BRACKETED = re.compile(
    rf"{_AT_WORD_START}{_LOCAL}\s*{_OPEN}\s*(?:at|@)\s*{_CLOSE}\s*"
    rf"{_LABEL}(?:{_ANY_DOT}{_LABEL})*{_ANY_DOT}{_TLD}",
    re.IGNORECASE,
)
# A bare "at" is common English, so it only counts when a spelled-out "dot" ends the domain.
_EMAIL_BARE_AT = re.compile(
    rf"{_AT_WORD_START}{_LOCAL}\s+at\s+{_LABEL}(?:{_ANY_DOT}{_LABEL})*{_WORD_DOT}{_TLD}",
    re.IGNORECASE,
)

_PROFILE_HOSTS = (
    r"linkedin\.com/(?:in|pub|sales/lead|sales/people)|github\.com|gitlab\.com|twitter\.com"
    r"|x\.com|facebook\.com|fb\.com|instagram\.com|tiktok\.com|t\.me|wa\.me|calendly\.com"
    r"|about\.me|keybase\.io|linktr\.ee|bsky\.app/profile"
)
_PROFILE_URL = re.compile(
    rf"(?<![\w.@-])(?:https?://)?(?:[\w-]{{1,63}}\.){{0,4}}(?:{_PROFILE_HOSTS})/[^\s<>\"'\])]+",
    re.IGNORECASE,
)

_SEP = r"[ \t().-]*"
_PHONE_INTERNATIONAL = re.compile(rf"(?<![\w.])(?:\+|00)\d{{1,3}}(?:{_SEP}\d){{7,12}}(?!\w)")
_PHONE_UK_NATIONAL = re.compile(rf"(?<![\w.])\(?0\d(?:{_SEP}\d){{8,9}}(?!\w)")

_LABELLED_HANDLE = re.compile(
    r"\b((?:twitter|telegram|signal|discord|skype|instagram|mastodon|bluesky|github|whatsapp)"
    r"\b[ \t]*(?:handle|username|user|id)?[ \t]*[:=][ \t]*)@?[\w.#-]{2,40}",
    re.IGNORECASE,
)
_AT_HANDLE = re.compile(r"(?<![\w@.\[])@[A-Za-z]\w{1,29}\b")

_Rule = tuple[str, re.Pattern[str], Callable[[re.Match[str]], str]]


def _token(category: str) -> Callable[[re.Match[str]], str]:
    return lambda _match: PII_TOKENS[category]


def _keep_label(match: re.Match[str]) -> str:
    return match.group(1) + PII_TOKENS["handle"]


_RULES: Final[tuple[_Rule, ...]] = (
    ("email", _EMAIL, _token("email")),
    ("email", _EMAIL_BRACKETED, _token("email")),
    ("email", _EMAIL_BARE_AT, _token("email")),
    ("profile_url", _PROFILE_URL, _token("profile_url")),
    ("phone", _PHONE_INTERNATIONAL, _token("phone")),
    ("phone", _PHONE_UK_NATIONAL, _token("phone")),
    ("handle", _LABELLED_HANDLE, _keep_label),
    ("handle", _AT_HANDLE, _token("handle")),
)


@dataclass(frozen=True)
class StripResult:
    """Cleaned text plus how many items of each category were removed (never the values)."""

    text: str
    counts: dict[str, int]


def _apply_once(text: str, counts: dict[str, int]) -> str:
    for category, pattern, replacement in _RULES:
        text, n = pattern.subn(replacement, text)
        if n:
            counts[category] = counts.get(category, 0) + n
    return text


def strip_pii(text: str) -> StripResult:
    """Remove emails, phone numbers, personal-profile URLs and handles from `text` (FR-15)."""
    counts: dict[str, int] = {}
    for _ in range(_MAX_PASSES):
        stripped = _apply_once(text, counts)
        if stripped == text:
            break
        text = stripped
    return StripResult(text=text, counts=counts)


@dataclass(frozen=True)
class PiiMatch:
    """Where strip A would remove something: category and code-point offsets, end exclusive."""

    category: str
    start: int
    end: int


def find_pii(text: str) -> list[PiiMatch]:
    """Locate emails, phones, profile URLs and handles in `text` without changing it (C31).

    One pass over the original text; the span of a labelled handle excludes its label.
    """
    found: list[PiiMatch] = []
    for category, pattern, _replacement in _RULES:
        for match in pattern.finditer(text):
            start = (
                match.end(1)
                if category == "handle" and match.re is _LABELLED_HANDLE
                else match.start()
            )
            if match.end() > start:
                found.append(PiiMatch(category, start, match.end()))
    return found
