"""The redaction pipeline (C34, FR-8, FR-9): detectors merged, allowlist applied, text replaced.

Pattern detection (C31) always runs. Model detectors (C32) add names and similar; their hits are
dropped when they sit wholly inside a skill from the lexicon or an employer the profile names
("Apache Spark" is not a person), but a pattern hit is never dropped. Over-redaction is preferred
to leaking: overlapping spans are unioned, and a referee section is removed as a whole block.
Organisations are not personal data and stay (employers drive matching).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Final

from pydantic import BaseModel, ConfigDict

from odyssean.cv.identity import PRONOUN_LINE, PRONOUN_SUFFIX, name_in_header
from odyssean.cv.sections import referee_ranges, split_sections
from odyssean.privacy.detectors import EntityDetector
from odyssean.privacy.patterns import detect_patterns
from odyssean.privacy.placeholders import apply_placeholders
from odyssean.privacy.spans import PiiSpan
from odyssean.reference.skills import load_skill_lexicon

REDACTOR_VERSION: Final = "redactor-1"
MIN_ALLOWLIST_CHARS: Final = 3
_KEPT_LABELS: Final = frozenset({"organisation"})


class RedactedText(BaseModel):
    """Redacted text plus the local-only map back (never logged, sent or put in a manifest)."""

    model_config = ConfigDict(frozen=True)

    text: str
    mapping: dict[str, str]
    counts: dict[str, int]
    redactor_version: str

    def __repr__(self) -> str:
        return f"RedactedText(counts={self.counts}, redactor_version={self.redactor_version!r})"


def _term_pattern(terms: Iterable[str]) -> re.Pattern[str] | None:
    usable = sorted({t.strip() for t in terms if len(t.strip()) >= MIN_ALLOWLIST_CHARS}, key=len)
    if not usable:
        return None
    alternation = "|".join(re.escape(term) for term in reversed(usable))
    return re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.IGNORECASE)


@lru_cache(maxsize=1)
def _lexicon_pattern() -> re.Pattern[str] | None:
    lexicon = load_skill_lexicon()
    terms = [s.label for s in lexicon.skills.values()]
    terms += list(lexicon.aliases) + list(lexicon.cased_aliases)
    return _term_pattern(terms)


def _protected_ranges(text: str, extra_terms: Iterable[str]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for pattern in (_lexicon_pattern(), _term_pattern(extra_terms)):
        if pattern is not None:
            ranges.extend(m.span() for m in pattern.finditer(text))
    return ranges


def _name_pattern(name: str) -> re.Pattern[str]:
    """The name in reading order or surname first (`Example, Ada`), over a line break, with
    trailing pronouns, which are protected, taken into the span."""
    words = [re.escape(word) for word in name.split()]
    gap = r"[ \t]*\r?\n?[ \t]*"
    forward = gap.join(words)
    surname_first = f",?{gap}".join([words[-1], gap.join(words[:-1])]) if len(words) > 1 else ""
    alternatives = f"(?:{forward}|{surname_first})" if surname_first else forward
    return re.compile(rf"(?<!\w){alternatives}(?!\w)(?:{PRONOUN_SUFFIX})?", re.IGNORECASE)


def _name_spans(text: str, protected: Sequence[tuple[int, int]]) -> list[PiiSpan]:
    """The header name and every later mention of it (case-insensitive, also across a line break,
    surname first, and with trailing pronouns), plus a pronoun-only line in the header; pattern
    rules only."""
    preamble = split_sections(text).preamble
    name = name_in_header(text, preamble)
    if name is None:
        return []
    found = [
        PiiSpan(start=m.start(), end=m.end(), label="person_name")
        for m in _name_pattern(name).finditer(text)
    ]
    header = text[preamble[0] : preamble[1]]
    found += [
        PiiSpan(start=preamble[0] + m.start(), end=preamble[0] + m.end(), label="person_name")
        for m in PRONOUN_LINE.finditer(header)
    ]
    return [span for span in found if not _inside(span, protected)]


# A house or flat number directly in front of a street name: "14", "14B", "27/A", "3-5",
# optionally led by "Flat 2," and followed by a comma. Models often start the span at the street.
_HOUSE_NUMBER: Final = re.compile(
    r"(?:(?:flat|apartment|apt|unit|no\.?)\s*\d+[a-z]?\s*,?\s*)?"
    r"\d+[a-z]?(?:[/-][a-z0-9]+)?\s*,?[ \t]*$",
    re.IGNORECASE,
)


def _with_house_number(text: str, span: PiiSpan) -> PiiSpan:
    """Widen a model address span to the left over the house number on the same line."""
    if span.label != "address":
        return span
    line_start = text.rfind("\n", 0, span.start) + 1
    found = _HOUSE_NUMBER.search(text[line_start : span.start])
    if found is None:
        return span
    return PiiSpan(start=line_start + found.start(), end=span.end, label=span.label)


def _inside(span: PiiSpan, ranges: Sequence[tuple[int, int]]) -> bool:
    return any(start <= span.start and span.end <= end for start, end in ranges)


class Redactor:
    """Run the always-on pattern pass and any extra detectors over CV text."""

    def __init__(self, detectors: Sequence[EntityDetector] = ()) -> None:
        self._detectors = tuple(detectors)

    @property
    def has_model_detector(self) -> bool:
        """True when at least one detector beyond the always-on pattern pass is configured."""
        return bool(self._detectors)

    @property
    def version(self) -> str:
        names = "+".join(["patterns", *(d.name for d in self._detectors)])
        return f"{REDACTOR_VERSION}:{names}"

    def spans(self, text: str, *, protected_terms: Iterable[str] = ()) -> list[PiiSpan]:
        """Every span the pipeline would replace in `text`, before overlaps are merged."""
        spans = detect_patterns(text)
        spans.extend(
            PiiSpan(start=a, end=b, label="referee_block") for a, b in referee_ranges(text)
        )
        protected = _protected_ranges(text, protected_terms)
        spans.extend(_name_spans(text, protected))
        for detector in self._detectors:
            spans.extend(
                _with_house_number(text, s)
                for s in detector.detect(text)
                if s.label not in _KEPT_LABELS and not _inside(s, protected)
            )
        return spans

    def redact(self, text: str, *, protected_terms: Iterable[str] = ()) -> RedactedText:
        """Redact `text`; `protected_terms` are employers (and similar) that must survive."""
        spans = self.spans(text, protected_terms=protected_terms)
        result = apply_placeholders(text, spans)
        return RedactedText(
            text=result.text,
            mapping=result.mapping,
            counts=result.counts,
            redactor_version=self.version,
        )
