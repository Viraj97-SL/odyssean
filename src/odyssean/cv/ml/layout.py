"""PDF lines with their layout: font size, bold, position, gaps (EXP-018).

The rule parser sees text only; the line classifier needs what the page looked like. This reads
the same pages with the same column detection as `cv.extract_pdf` (it calls `find_columns`), but
keeps each line's geometry. `align_lines` then attaches that geometry to the lines of the text
the parser was given, matching by text, because the parser's reading order (banner first, table
cells joined) is not the geometric one. A line that finds no match keeps `None` and the models
abstain on it.
"""

from __future__ import annotations

import itertools
import re
import statistics
from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Final

from odyssean.cv.extract_pdf import Word, clean_glyphs, find_columns

_SPACE: Final = re.compile(r"\s+")
_BOLD_MARK: Final = "bold"


@dataclass(frozen=True)
class LayoutLine:
    """One visual line of a page. Positions are in points, `gap_above` in points to the line
    above it in the same column (a large value for the first line of a column)."""

    text: str
    page: int
    column: int
    columns: int
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    bold: float  # share of the line's letters set in a bold face
    page_width: float
    page_height: float
    gap_above: float
    gap_below: float


def line_key(text: str) -> str:
    """The text with whitespace collapsed, the key the parser's lines are matched on."""
    return _SPACE.sub(" ", clean_glyphs(text)).strip()


def _bold_share(chars: Sequence[dict[str, Any]]) -> float:
    letters = [c for c in chars if str(c.get("text", "")).strip()]
    if not letters:
        return 0.0
    bold = sum(1 for c in letters if _BOLD_MARK in str(c.get("fontname", "")).lower())
    return bold / len(letters)


def _column_lines(page: Any, low: float, high: float) -> list[dict[str, Any]]:
    side = page.filter(lambda obj: obj.get("object_type") != "char" or low <= obj["x0"] < high)
    lines: list[dict[str, Any]] = side.extract_text_lines()
    return lines


def _page_lines(page: Any, number: int) -> list[LayoutLine]:
    words = [Word(w["x0"], w["x1"]) for w in page.extract_words()]
    found = find_columns(words) if words else None
    splits = found[1] if found is not None else []
    edges = [float("-inf"), *splits, float("inf")]
    out: list[LayoutLine] = []
    for column, (low, high) in enumerate(itertools.pairwise(edges)):
        raw = sorted(_column_lines(page, low, high), key=lambda line: line["top"])
        for index, line in enumerate(raw):
            above = raw[index - 1]["bottom"] if index else None
            below = raw[index + 1]["top"] if index + 1 < len(raw) else None
            chars = line["chars"]
            out.append(
                LayoutLine(
                    text=line_key(line["text"]),
                    page=number,
                    column=column,
                    columns=len(edges) - 1,
                    x0=float(line["x0"]),
                    x1=float(line["x1"]),
                    top=float(line["top"]),
                    bottom=float(line["bottom"]),
                    size=float(max(c["size"] for c in chars)),
                    bold=_bold_share(chars),
                    page_width=float(page.width),
                    page_height=float(page.height),
                    gap_above=float(line["top"] - above) if above is not None else 99.0,
                    gap_below=float(below - line["bottom"]) if below is not None else 99.0,
                )
            )
    return out


def layout_lines(data: bytes) -> list[LayoutLine]:
    """Every non-empty line of every page of a PDF, column by column, top to bottom."""
    import pdfplumber  # the `cv` / `cv-ml-lite` extra, imported lazily

    out: list[LayoutLine] = []
    with pdfplumber.open(BytesIO(data)) as pdf:
        for number, page in enumerate(pdf.pages):
            out.extend(line for line in _page_lines(page, number) if line.text)
    return out


def body_size(lines: Sequence[LayoutLine]) -> float:
    """The typical text size of the document: the median over its characters' line sizes,
    weighted by line length."""
    sizes = [line.size for line in lines for _ in range(max(len(line.text), 1))]
    return statistics.median(sizes) if sizes else 10.0


def align_lines(text_lines: Sequence[str], layout: Sequence[LayoutLine]) -> list[LayoutLine | None]:
    """For each line of the parser's text, the layout line with the same text (first unused one),
    or None when no layout line reads the same (a joined table row, a blank line)."""
    pool: dict[str, deque[LayoutLine]] = defaultdict(deque)
    for line in layout:
        pool[line.text].append(line)
    matched: list[LayoutLine | None] = []
    for text in text_lines:
        key = line_key(text)
        candidates = pool.get(key)
        matched.append(candidates.popleft() if key and candidates else None)
    return matched
