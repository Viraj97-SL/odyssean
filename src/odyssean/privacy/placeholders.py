"""Typed placeholders and the local placeholder map (FR-8).

The same value gets the same placeholder (`[EMAIL_1]`), so the redacted text keeps its
structure. The map from placeholder to original value exists only in memory (or the local CV
store); it is never logged, sent or put in a manifest.
"""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict

from odyssean.privacy.spans import PiiSpan, merge_spans


class PlaceholderResult(BaseModel):
    """Text with entities replaced, and the local-only map back to the originals."""

    model_config = ConfigDict(frozen=True)

    text: str
    mapping: dict[str, str]
    counts: dict[str, int]

    def __repr__(self) -> str:  # never print originals by accident (NFR-2)
        return f"PlaceholderResult(counts={self.counts})"


def apply_placeholders(text: str, spans: Iterable[PiiSpan]) -> PlaceholderResult:
    """Replace each (merged) span with `[LABEL_n]`; spans beyond `text` are ignored."""
    ids: dict[tuple[str, str], str] = {}
    mapping: dict[str, str] = {}
    next_n: dict[str, int] = {}
    counts: dict[str, int] = {}
    pieces: list[str] = []
    cursor = 0
    for span in merge_spans(s for s in spans if s.end <= len(text)):
        value = text[span.start : span.end]
        key = (span.label, value.casefold())
        if key not in ids:
            next_n[span.label] = next_n.get(span.label, 0) + 1
            ids[key] = f"[{span.label.upper()}_{next_n[span.label]}]"
            mapping[ids[key]] = value
        counts[span.label] = counts.get(span.label, 0) + 1
        pieces += [text[cursor : span.start], ids[key]]
        cursor = span.end
    pieces.append(text[cursor:])
    return PlaceholderResult(text="".join(pieces), mapping=mapping, counts=counts)
