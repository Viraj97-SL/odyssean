"""Text normalisation with an offset map, so source spans can be verified (FR-4, C22).

PDF and DOCX extraction produces ligatures, non-breaking spaces, zero-width characters and
irregular whitespace. A `SourceSpan` quote is checked against the *normalised* text, and
`NormalisedText.to_original` maps a normalised span back to the extracted text for display in
context. Stdlib only: this module is imported by the base install's tests and the sandbox worker.
"""

from __future__ import annotations

import unicodedata
from bisect import bisect_left
from dataclasses import dataclass
from typing import Final

_INVISIBLE: Final = frozenset("\u200b\u200c\u200d\u2060\ufeff\u00ad")


@dataclass(frozen=True)
class NormalisedText:
    """Normalised text plus, for each of its characters, the half-open range it came from."""

    text: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def to_original(self, start: int, end: int) -> tuple[int, int]:
        """Original (extracted-text) range covering normalised characters `start` to `end`."""
        if not 0 <= start < end <= len(self.text):
            raise ValueError("span is outside the normalised text")
        return self.starts[start], self.ends[end - 1]

    def to_normalised(self, position: int) -> int:
        """First normalised offset at or after `position` of the extracted text.

        Use it for both ends of a half-open range found in the extracted text (for example a
        section from `cv.sections`) to get the offsets that `SourceSpan` and `verify_span` use.
        """
        return bisect_left(self.starts, position)


def _clusters(original: str) -> list[tuple[int, int]]:
    """Ranges of a base character plus its following combining marks."""
    spans: list[tuple[int, int]] = []
    for index, char in enumerate(original):
        if spans and unicodedata.combining(char) and char not in _INVISIBLE:
            spans[-1] = (spans[-1][0], index + 1)
        else:
            spans.append((index, index + 1))
    return spans


def normalise(original: str) -> NormalisedText:
    """NFKC per cluster, whitespace runs collapsed to one space, invisible characters dropped."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    pending_space: tuple[int, int] | None = None
    for begin, finish in _clusters(original):
        cluster = unicodedata.normalize("NFKC", original[begin:finish])
        cluster = "".join(c for c in cluster if c not in _INVISIBLE)
        if not cluster:
            continue
        if cluster.isspace():
            low = pending_space[0] if pending_space else begin
            pending_space = (low, finish)
            continue
        if pending_space and chars:
            chars.append(" ")
            starts.append(pending_space[0])
            ends.append(pending_space[1])
        pending_space = None
        for char in cluster:
            chars.append(char)
            starts.append(begin)
            ends.append(finish)
    return NormalisedText("".join(chars), tuple(starts), tuple(ends))


def verify_span(norm: NormalisedText, start: int, end: int, quote: str) -> bool:
    """True if `quote`, normalised the same way, is the text at [start, end).

    Edge spaces are ignored on both sides (a quote is normalised and so loses them); the
    content between must match exactly.
    """
    if not 0 <= start < end <= len(norm.text):
        return False
    wanted = normalise(quote).text.strip()
    return bool(wanted) and wanted == norm.text[start:end].strip()
