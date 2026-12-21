"""Two text columns that a plain-text export kept side by side (FR-2, FR-3). Stdlib only.

A CV saved as layout-preserving text (`pdftotext -layout`, a copy from a viewer) keeps its two
columns on the same lines, separated by a run of spaces, so a sidebar heading shares a line with
a sentence of the profile. `unfold_columns` finds the column at which the right-hand text starts
on many lines, and returns the text with the left column first and the right column after it;
lines that cross the gutter (a name banner) stay where they are. Nothing is unfolded unless both
columns hold a section heading of their own, so a date column, a skills table or right-aligned
dates are never mistaken for a second column. The PDF path does this from word positions
(`cv.extract_pdf`); this is the same repair for text that arrives already flattened.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Final

from odyssean.cv.sections import is_heading_line

MIN_ALIGNED_ROWS: Final = 5  # lines whose right-hand text starts at the same column
MIN_GUTTER: Final = 2  # spaces that separate the columns
_STARTS: Final = re.compile(rf"(?:^|(?<=\S)) {{{MIN_GUTTER},}}(?=\S)")


def _right_starts(line: str) -> list[int]:
    """Columns at which text starts after a run of spaces (leading indentation included)."""
    return [match.end() for match in _STARTS.finditer(line)]


def _edge(lines: list[str]) -> int | None:
    """The column where the right-hand text starts on the most lines, if on enough of them."""
    counts = Counter(start for line in lines for start in _right_starts(line))
    if not counts:
        return None
    edge, rows = max(counts.items(), key=lambda item: (item[1], -item[0]))
    return edge if rows >= MIN_ALIGNED_ROWS else None


def _halves(line: str, edge: int) -> tuple[str, str] | None:
    """`(left, right)` of a line that keeps the gutter clear, None for a line that crosses it."""
    if len(line.rstrip()) <= edge - MIN_GUTTER:
        return line.rstrip(), ""
    if line[edge - MIN_GUTTER : edge].strip():
        return None
    return line[:edge].rstrip(), line[edge:].rstrip()


def _both_hold_headings(rows: list[tuple[str, str] | None]) -> bool:
    split = [row for row in rows if row is not None]
    return any(is_heading_line(left) for left, _ in split) and any(
        is_heading_line(right) for _, right in split
    )


def _flush(left: list[str], right: list[str], out: list[str]) -> None:
    out.extend(left)
    out.extend(right)
    left.clear()
    right.clear()


def unfold_columns(text: str) -> str:
    """`text` with a side-by-side right column moved below the left one; unchanged otherwise."""
    lines = text.split("\n")
    edge = None if "\t" in text else _edge(lines)
    if edge is None:
        return text
    rows = [_halves(line, edge) for line in lines]
    if not _both_hold_headings(rows):
        return text
    out: list[str] = []
    left: list[str] = []
    right: list[str] = []
    for line, row in zip(lines, rows, strict=True):
        if row is None:
            _flush(left, right, out)
            out.append(line)
            continue
        if row[0] or not row[1]:
            left.append(row[0])
        if row[1]:
            right.append(row[1])
    _flush(left, right, out)
    return "\n".join(out)
