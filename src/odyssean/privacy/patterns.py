"""Deterministic first-pass detector (C31, FR-8): strip A's patterns plus UK-specific ones.

Needs no model and no extra: emails, phones, profile URLs and handles come from `pii.strip`;
postcode, National Insurance number, street address and a labelled date of birth are added here.
Presidio's recognisers (optional, `cv` extra) add to these; they never replace them. The rules
prefer removing too much to leaking, and every quantifier is bounded (NFR-2).
"""

from __future__ import annotations

import re
from typing import Final

from odyssean.pii.strip import find_pii
from odyssean.privacy.spans import EntityLabel, PiiSpan

PATTERN_TYPES: Final = frozenset(
    {"email", "phone", "postcode", "ni_number", "address", "url", "handle", "date_of_birth"}
)
_STRIP_LABELS: Final[dict[str, EntityLabel]] = {
    "email": "email",
    "phone": "phone",
    "profile_url": "url",
    "handle": "handle",
}

_POSTCODE = re.compile(r"(?<![\w])[A-Z]{1,2}\d[A-Z\d]?[ \t]?\d[A-Z]{2}(?![\w])")
# Any two-letter prefix: Presidio's NINO rule rejects invalid prefixes such as "QQ", which a
# redactor must still remove (the synthetic set uses QQ because it can never be a real number).
_NI_NUMBER = re.compile(r"(?<![\w])[A-Z]{2}[ \t]?\d{2}[ \t]?\d{2}[ \t]?\d{2}[ \t]?[A-D](?![\w])")
_STREET_SUFFIX = (
    "Road|Street|Lane|Row|Close|Avenue|Drive|Way|Court|Place|Gardens|Crescent|Terrace|Square"
    "|Grove|Hill|Walk|Mews|Park|Rise|Green|Gate|View|Terrace|Parade|Vale"
)
_ADDRESS = re.compile(
    rf"(?<![\w.,])\d{{1,4}}[A-Za-z]?[ \t]+(?:[A-Z][\w'-]{{1,24}}[ \t]+){{0,3}}"
    rf"(?:{_STREET_SUFFIX})\b"
)
_DATE = r"\d{1,2}(?:st|nd|rd|th)?[ \t/.-]+(?:[A-Za-z]{3,9}|\d{1,2})[ \t,/.-]+\d{2,4}"
_DOB = re.compile(
    rf"(?i:\b(?:date[ \t]+of[ \t]+birth|d\.?o\.?b\.?|born(?:[ \t]+on)?)\b)"
    rf"[ \t]*[:\-]?[ \t]*({_DATE})"
)

_UK_RULES: Final[tuple[tuple[EntityLabel, re.Pattern[str], int], ...]] = (
    ("postcode", _POSTCODE, 0),
    ("ni_number", _NI_NUMBER, 0),
    ("address", _ADDRESS, 0),
    ("date_of_birth", _DOB, 1),
)


def detect_patterns(text: str) -> list[PiiSpan]:
    """All pattern-detectable entities in `text`, unmerged, ordered by start offset."""
    spans = [
        PiiSpan(start=m.start, end=m.end, label=_STRIP_LABELS[m.category])
        for m in find_pii(text)
        if m.category in _STRIP_LABELS
    ]
    for label, pattern, group in _UK_RULES:
        spans.extend(
            PiiSpan(start=m.start(group), end=m.end(group), label=label)
            for m in pattern.finditer(text)
            if m.end(group) > m.start(group)
        )
    return sorted(spans, key=lambda s: (s.start, s.end))
