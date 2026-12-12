"""PII strip B (FR-15): recruiter and poster names, found by field and by pattern.

Three mechanisms, all deterministic, local and size-bounded (NFR-2):
- Field: values under contact-like keys of a vendor payload (`recruiter`, `contact`, `by`, ...)
  are redacted and their names are collected.
- Pattern: capitalised names after contact cues ("Contact: Jane Doe", "Posted by ...") and in
  sign-offs ("Kind regards, Jane Doe").
- Known names: names collected from fields are removed from every other text value too.

Phrases passed as `protected` (the company name) are masked while names are removed, so a
recruiter called "Jane Doe" cannot damage "Jane Street". Known trade-off, as in strip A: the
rules prefer removing too much over leaking ("Contact Google" loses "Google").
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final, NamedTuple

from odyssean.pii.strip import PII_TOKENS, StripResult, strip_pii

MAX_PASSES: Final = 5
MAX_KNOWN_NAMES: Final = 50
MAX_NAME_CHARS: Final = 80
MAX_DEPTH: Final = 32
MIN_SINGLE_NAME_CHARS: Final = 3
MIN_TOKEN_CHARS: Final = 3
REDACTED: Final = "[redacted]"
_MASK_OPEN, _MASK_CLOSE = "\ue000", "\ue001"


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_NAME_KEYS: Final = _words(
    "recruiter recruiter_name recruiter_info contact contacts contact_name contact_person "
    "contact_info poster posted_by author author_name by user username hiring_manager "
    "hiring_manager_name submitter created_by consultant consultant_name agent"
)
_PERSON_LEAF_KEYS: Final = _words(
    "name full_name first_name last_name display_name given_name family_name surname"
)
_CONTACT_DETAIL_KEYS: Final = _words(
    "email contact_email recruiter_email phone telephone mobile contact_phone recruiter_phone "
    "linkedin linkedin_url twitter handle"
)

_NAME = (
    r"[A-Z][\w'\u2019-]{1,24}"
    r"(?:[ \t]+(?:(?:van|von|der|den|de|da|del|di|le|la|bin|ibn|al|el)[ \t]+){0,2}"
    r"[A-Z][\w'\u2019-]{1,24}){0,2}"
)
_SEPARATOR = r"(?:[ \t]{0,3}[:\-\u2013\u2014][ \t]{0,3}|[ \t]{1,3})(?:<[^<>]{1,20}>)*"
_CUES = (
    r"contact(?:[ \t]+person)?|please[ \t]+contact|recruiter|recruitment[ \t]+consultant"
    r"|consultant|talent[ \t]+partner|hiring[ \t]+manager|posted[ \t]+by|listed[ \t]+by"
    r"|submitted[ \t]+by|ask[ \t]+for|attn|attention|fao|point[ \t]+of[ \t]+contact"
    r"|reach[ \t]+out[ \t]+to|speak[ \t]+(?:to|with)|talk[ \t]+to|call|email|message|apply[ \t]+to"
)
_SIGN_OFFS = (
    r"kind[ \t]+regards|best[ \t]+regards|warm[ \t]+regards|regards|many[ \t]+thanks|thanks"
    r"|thank[ \t]+you|best[ \t]+wishes|cheers|sincerely|yours[ \t]+sincerely"
    r"|yours[ \t]+faithfully|best"
)
_CUE_NAME = re.compile(rf"(?P<lead>\b(?i:{_CUES}){_SEPARATOR})(?P<name>{_NAME})")
_SIGNATURE = re.compile(
    rf"(?P<lead>\b(?i:{_SIGN_OFFS})"
    rf"(?:[ \t]{{0,3}},\s{{0,5}}|[ \t]{{0,3}}(?:\r?\n|<br\s*/?>)\s{{0,5}}))"
    rf"(?P<name>{_NAME})(?=[ \t]*(?:$|<))",
    re.MULTILINE,
)
# Capitalised words that follow a contact cue without being a person's name.
_NOT_NAMES: Final = _words(
    "us details information info the our your my their team teams hr human recruitment "
    "recruiting talent hiring careers career support sales office company department resources "
    "manager director head lead senior junior principal we i you if for to on at via through "
    "directly now today here this that a an and or with please thanks thank regards best kind "
    "many all any ai data ml machine engineering engineer scientist analytics apply "
    "application applications email phone tel mobile website page link form portal"
)


class PayloadResult(NamedTuple):
    """Cleaned payload, the names that were found in contact fields, and counts per category."""

    payload: dict[str, Any]
    names: tuple[str, ...]
    counts: dict[str, int]


def _bump(counts: dict[str, int], category: str, amount: int = 1) -> None:
    if amount:
        counts[category] = counts.get(category, 0) + amount


def _trim_to_name(candidate: str) -> tuple[str, str]:
    """Split a regex match into (name, leftover) at the first non-name word."""
    tokens = candidate.split()
    kept: list[str] = []
    for token in tokens:
        if token.casefold() in _NOT_NAMES:
            break
        kept.append(token)
    return " ".join(kept), " ".join(tokens[len(kept) :])


def _pattern_replacer(counts: dict[str, int]) -> Callable[[re.Match[str]], str]:
    def replace(match: re.Match[str]) -> str:
        name, leftover = _trim_to_name(match["name"])
        if not name:
            return match[0]
        _bump(counts, "name")
        return match["lead"] + PII_TOKENS["name"] + (f" {leftover}" if leftover else "")

    return replace


def _name_regex(name: str) -> re.Pattern[str]:
    words = r"\s+".join(re.escape(word) for word in name.split())
    return re.compile(rf"(?<!\w){words}(?!\w)", re.IGNORECASE)


def _usable_names(names: Iterable[str]) -> list[str]:
    unique: dict[str, str] = {}
    for raw in names:
        name = " ".join(str(raw).split())[:MAX_NAME_CHARS]
        if len(name.split()) == 1 and len(name) < MIN_SINGLE_NAME_CHARS:
            continue
        if len(name) >= MIN_SINGLE_NAME_CHARS - 1:
            unique.setdefault(name.casefold(), name)
    return sorted(unique.values(), key=len, reverse=True)[:MAX_KNOWN_NAMES]


def _remove_known(text: str, names: list[str], counts: dict[str, int]) -> str:
    replacement = PII_TOKENS["name"]
    for name in names:
        text, n = _name_regex(name).subn(replacement, text)
        _bump(counts, "name", n)
        tokens = [t for t in name.split() if len(t) >= MIN_TOKEN_CHARS and t[0].isupper()]
        for token in tokens if len(name.split()) > 1 else []:
            text, n = re.compile(rf"(?<!\w){re.escape(token)}(?!\w)").subn(replacement, text)
            _bump(counts, "name", n)
    return text


def _mask(text: str, protected: list[str]) -> tuple[str, list[str]]:
    kept: list[str] = []
    for phrase in protected:
        if not phrase.strip():
            continue

        def hide(match: re.Match[str]) -> str:
            kept.append(match[0])
            return f"{_MASK_OPEN}{len(kept) - 1}{_MASK_CLOSE}"

        text = _name_regex(phrase).sub(hide, text)
    return text, kept


def _unmask(text: str, kept: list[str]) -> str:
    for index in range(len(kept) - 1, -1, -1):
        text = text.replace(f"{_MASK_OPEN}{index}{_MASK_CLOSE}", kept[index])
    return text


def _one_pass(text: str, names: list[str], counts: dict[str, int]) -> str:
    text = _remove_known(text, names, counts)
    replacer = _pattern_replacer(counts)
    return _SIGNATURE.sub(replacer, _CUE_NAME.sub(replacer, text))


def strip_names(
    text: str, known_names: Iterable[str] = (), protected: Iterable[str] = ()
) -> StripResult:
    """Remove recruiter and poster names from `text` (FR-15).

    `known_names` come from contact fields and are removed wherever they occur; `protected`
    phrases (the company name) are never altered.
    """
    protected_list = [p for p in protected if p.strip()]
    guard = {p.casefold() for p in protected_list}
    names = [n for n in _usable_names(known_names) if n.casefold() not in guard]
    counts: dict[str, int] = {}
    masked, kept = _mask(text, protected_list)
    for _ in range(MAX_PASSES):
        stripped = _one_pass(masked, names, counts)
        if stripped == masked:
            break
        masked = stripped
    return StripResult(text=_unmask(masked, kept), counts=counts)


def _normalise_key(key: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).casefold()).strip("_")


def _string_leaves(value: Any, depth: int = 0) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif depth < MAX_DEPTH and isinstance(value, Mapping):
        for item in value.values():
            yield from _string_leaves(item, depth + 1)
    elif depth < MAX_DEPTH and isinstance(value, list | tuple):
        for item in value:
            yield from _string_leaves(item, depth + 1)


def _redact_subtree(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return REDACTED
    if depth >= MAX_DEPTH:
        return REDACTED
    if isinstance(value, Mapping):
        return {k: _redact_subtree(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_subtree(v, depth + 1) for v in value]
    return value


def _person_names(value: Any) -> Iterable[str]:
    """Names inside a contact-like value: the string itself, or its name-like leaves."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if _normalise_key(key) in _PERSON_LEAF_KEYS | _NAME_KEYS:
                yield from _string_leaves(item)
    else:
        yield from _string_leaves(value)


def _redact_fields(value: Any, names: list[str], counts: dict[str, int], depth: int = 0) -> Any:
    if depth >= MAX_DEPTH:
        _bump(counts, "depth_limit")
        return REDACTED
    if isinstance(value, Mapping):
        return {k: _redact_entry(k, v, names, counts, depth) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact_fields(v, names, counts, depth + 1) for v in value]
    return value


def _redact_entry(
    key: object, value: Any, names: list[str], counts: dict[str, int], depth: int
) -> Any:
    normal = _normalise_key(key)
    if normal in _NAME_KEYS and value not in (None, "", [], {}):
        found = list(_person_names(value))
        names.extend(found)
        _bump(counts, "name", len(found))
        return PII_TOKENS["name"] if isinstance(value, str) else _redact_subtree(value)
    if normal in _CONTACT_DETAIL_KEYS and isinstance(value, str) and value:
        _bump(counts, "email" if "mail" in normal else "phone")
        return REDACTED
    return _redact_fields(value, names, counts, depth + 1)


def _clean_text(
    value: Any, names: list[str], protected: list[str], counts: dict[str, int], depth: int = 0
) -> Any:
    if isinstance(value, str):
        stripped = strip_pii(value)
        named = strip_names(stripped.text, names, protected)
        for source in (stripped.counts, named.counts):
            for category, amount in source.items():
                _bump(counts, category, amount)
        return named.text
    if depth >= MAX_DEPTH:
        return value
    if isinstance(value, Mapping):
        return {k: _clean_text(v, names, protected, counts, depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean_text(v, names, protected, counts, depth + 1) for v in value]
    return value


def strip_payload(payload: Mapping[str, Any], protected: Iterable[str] = ()) -> PayloadResult:
    """Strip a vendor payload: contact fields are redacted, then every text leaf is cleaned.

    The input is never mutated. Names found in contact fields are returned so that the caller
    can remove them from the description, title and other free text as well.
    """
    counts: dict[str, int] = {}
    found: list[str] = []
    redacted = _redact_fields(dict(payload), found, counts)
    names = _usable_names(found)
    cleaned = _clean_text(redacted, names, list(protected), counts)
    return PayloadResult(payload=cleaned, names=tuple(names), counts=counts)
