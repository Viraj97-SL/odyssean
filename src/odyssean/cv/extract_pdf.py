"""PDF text extraction, extractor A (FR-2, C19): pdfplumber plus a layout heuristic.

`TextExtractor` is the seam between this extractor and the Docling fallback (C20): both return a
`PdfText` and the router picks one from the layout the heuristic reports. The heuristic is cheap
and geometric: it looks for a vertical gutter that (almost) no word crosses, ruled tables, and the
amount of text per page. A single-column CV stays with pdfplumber; two columns, a sidebar or a
table are better read by a layout model. An image-only file raises `NoExtractableText` (OCR is
out of scope). This module runs inside the sandbox child (job `extract_pdf`) and needs the `cv`
extra; `layout_from_words` is pure so it can be tested without a PDF.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from odyssean.cv.dates import find_date_range
from odyssean.domain.errors import NoExtractableText

LayoutKind = Literal["single_column", "two_column", "sidebar", "table"]
PdfMethod = Literal["pdfplumber", "docling"]

MIN_CHARS_PER_PAGE: Final = 40  # below this a page is treated as having no text layer
GUTTER_MIN_PT: Final = 10.0
GUTTER_MAX_CROSSING: Final = 0.03  # share of words that may straddle a gutter (a banner line)
MIN_SIDE_SHARE: Final = 0.15  # each side of a gutter must hold this share of the words
SIDEBAR_MAX_WIDTH_SHARE: Final = 0.4  # a side narrower than this share of the text is a sidebar


_CID: Final = re.compile(r"\(cid:(\d+)\)")
_BULLET_CID: Final = "127"  # the standard-font bullet that pdfplumber cannot map to a character


def clean_glyphs(text: str) -> str:
    """Map the unmapped bullet glyph `(cid:127)` to a bullet; drop other unmapped glyphs."""
    return _CID.sub(lambda m: "\u2022" if m.group(1) == _BULLET_CID else "", text)


@dataclass(frozen=True)
class Word:
    x0: float
    x1: float


@dataclass(frozen=True)
class LayoutReport:
    kind: LayoutKind
    pages: int
    chars_per_page: float
    table_count: int
    gutter_pages: int

    @property
    def recommended_method(self) -> PdfMethod:
        """The routing rule C20 applies: only a plain single column stays with pdfplumber."""
        return "pdfplumber" if self.kind == "single_column" else "docling"


@dataclass(frozen=True)
class PdfText:
    text: str
    method: PdfMethod
    layout: LayoutReport


class TextExtractor(Protocol):
    """Turns PDF bytes into text; implemented by pdfplumber here and by Docling in C20."""

    name: PdfMethod

    def extract(self, data: bytes) -> PdfText: ...


def _coverage(words: Sequence[Word], low: int, high: int) -> list[int]:
    counts = [0] * (high - low + 1)
    for word in words:
        for x in range(max(low, int(word.x0)), min(high, int(word.x1)) + 1):
            counts[x - low] += 1
    return counts


def _find_gutter(counts: list[int], limit: float) -> tuple[int, int] | None:
    """The widest run of at least GUTTER_MIN_PT bins crossed by at most `limit` words, away from
    the edges of the text; (first bin, last bin) or None."""
    best: tuple[int, int] | None = None
    start: int | None = None
    for index, value in enumerate([*counts, limit + 1]):
        if value <= limit and start is None:
            start = index
        elif value > limit and start is not None:
            run = (start, index - 1)
            wide = run[1] - run[0] + 1 >= GUTTER_MIN_PT
            inside = run[0] > 0 and run[1] < len(counts) - 1
            if wide and inside and (best is None or run[1] - run[0] > best[1] - best[0]):
                best = run
            start = None
    return best


def find_gutter_split(words: Sequence[Word]) -> tuple[LayoutKind, float] | None:
    """`(kind, split_x)` when the words of one page split around a gutter, else None.

    `kind` is `two_column` or `sidebar`; `split_x` is where the gutter ends, so the right column
    starts there. A line of the left column that runs a little into the gutter stays whole."""
    if len(words) < 2:
        return None
    low = int(min(w.x0 for w in words))
    high = int(max(w.x1 for w in words))
    gutter = _find_gutter(_coverage(words, low, high), GUTTER_MAX_CROSSING * len(words))
    if gutter is None:
        return None
    split = low + (gutter[0] + gutter[1]) / 2
    left = [w for w in words if w.x1 <= split]
    right = [w for w in words if w.x0 >= split]
    if min(len(left), len(right)) < MIN_SIDE_SHARE * len(words):
        return None
    narrow = min(split - low, high - split) / (high - low)
    return ("sidebar" if narrow < SIDEBAR_MAX_WIDTH_SHARE else "two_column"), low + gutter[1] + 1


def page_gutter(words: Sequence[Word]) -> LayoutKind | None:
    """`two_column` or `sidebar` when the words of one page split around a gutter, else None."""
    found = find_gutter_split(words)
    return found[0] if found else None


def layout_from_words(
    pages: Sequence[Sequence[Word]], *, table_count: int, char_count: int
) -> LayoutReport:
    """Classify a document from per-page word boxes; tables win, then sidebar, then columns."""
    gutters = [kind for kind in (page_gutter(words) for words in pages) if kind is not None]
    kind: LayoutKind = "single_column"
    if table_count:
        kind = "table"
    elif gutters:
        kind = "sidebar" if "sidebar" in gutters else "two_column"
    page_count = max(len(pages), 1)
    return LayoutReport(kind, len(pages), char_count / page_count, table_count, len(gutters))


_WHITESPACE: Final = re.compile(r"\s+")


def _is_date_range(text: str) -> bool:
    found = find_date_range(text)
    return found is not None and found.begin == 0 and found.finish == len(text)


def _date_tail(cell: str) -> tuple[str, str] | None:
    """`(lines before, date range)` when the cell ends in a date range, else None."""
    lines = [line.strip() for line in cell.split("\n") if line.strip()]
    for index in range(len(lines)):
        stamp = _WHITESPACE.sub(" ", " ".join(lines[index:]))
        if _is_date_range(stamp):
            return "\n".join(lines[:index]), stamp
    return None


def row_text(cells: Sequence[str]) -> str:
    """One table row as lines of CV text.

    A date cell (a section heading may sit above its dates) moves after the first line of its
    neighbour, which is how a single-column CV reads; any other two-cell row is `label: value`."""
    filled = [cell.strip() for cell in cells if cell and cell.strip()]
    if len(filled) <= 1:
        return filled[0] if filled else ""
    if len(filled) == 2:
        for dated, other in (filled, filled[::-1]):
            tail = _date_tail(dated)
            if tail is not None:
                preface, stamp = tail
                head, _, rest = other.partition("\n")
                return "\n".join(part for part in (preface, head, stamp, rest) if part)
        *above, label = filled[0].split("\n")
        pair = f"{_WHITESPACE.sub(' ', label).strip()}: {_WHITESPACE.sub(' ', filled[1])}"
        return "\n".join([*above, pair])
    return "\n".join(filled)


_BANNER_MIN_RATIO: Final = 1.4  # a banner line is set at least this much larger than the body
_TextLine = tuple[float, str]  # (font size of the line, text)


def banner_first(
    left: Sequence[_TextLine], right: Sequence[_TextLine], body_size: float
) -> list[str]:
    """Column lines in reading order, a large heading line (the name) first.

    A sidebar CV puts the name at the top of the main column but the contact details in the
    sidebar; reading the sidebar first would leave the name after them. The first line of a
    column, when set well above the body size, is read before both columns."""
    banners = [
        column[0]
        for column in (left, right)
        if column and column[0][0] >= _BANNER_MIN_RATIO * body_size
    ]
    top = max(banners, key=lambda line: line[0], default=None)
    rest = [line for line in [*left, *right] if line is not top]
    return [line[1] for line in ([top] if top else []) + rest]


def _side_lines(page: Any, split: float, *, left: bool) -> list[_TextLine]:
    side = page.filter(lambda obj: obj.get("object_type") != "char" or (obj["x0"] < split) == left)
    return [
        (max(c["size"] for c in line["chars"]), line["text"]) for line in side.extract_text_lines()
    ]


def _column_text(page: Any, split: float) -> str:
    """The columns of a page one after the other, each read top to bottom, name line first."""
    sizes = sorted(c["size"] for c in page.chars)
    body = sizes[len(sizes) // 2] if sizes else 0.0
    left = _side_lines(page, split, left=True)
    right = _side_lines(page, split, left=False)
    return "\n".join(banner_first(left, right, body))


def _table_text(page: Any, tables: list[Any]) -> str:
    """Text outside tables by line, and each table row as `row_text`, in vertical order."""

    def outside(obj: dict[str, Any]) -> bool:
        if obj.get("object_type") != "char":
            return True
        return not any(
            t.bbox[0] <= obj["x0"]
            and obj["x1"] <= t.bbox[2]
            and t.bbox[1] <= obj["top"] <= t.bbox[3]
            for t in tables
        )

    items: list[tuple[float, str]] = [
        (line["top"], line["text"]) for line in page.filter(outside).extract_text_lines()
    ]
    for table in tables:
        for row in table.rows:
            cells = [
                page.within_bbox(cell).extract_text() or "" if cell else "" for cell in row.cells
            ]
            items.append((row.bbox[1], row_text(cells)))
    return "\n".join(text for _, text in sorted(items, key=lambda item: item[0]) if text)


def _page_text(page: Any, words: list[Word]) -> str:
    """Reading-order text of one page: table rows, columns one after the other, or plain."""
    tables = page.find_tables()
    if tables:
        return _table_text(page, tables)
    found = find_gutter_split(words)
    if found is not None:
        return _column_text(page, found[1])
    return str(page.extract_text() or "")


class PdfplumberExtractor:
    """Extractor A: pdfplumber text in reading order plus the layout report."""

    name: PdfMethod = "pdfplumber"

    def extract(self, data: bytes) -> PdfText:
        import pdfplumber  # the `cv` extra: imported lazily so the base install never needs it

        texts: list[str] = []
        boxes: list[list[Word]] = []
        tables = chars = 0
        with pdfplumber.open(BytesIO(data)) as pdf:
            for page in pdf.pages:
                words = [Word(w["x0"], w["x1"]) for w in page.extract_words()]
                texts.append(_page_text(page, words))
                boxes.append(words)
                tables += len(page.find_tables())
                chars += len(page.chars)
        layout = layout_from_words(boxes, table_count=tables, char_count=chars)
        if layout.chars_per_page < MIN_CHARS_PER_PAGE:
            raise NoExtractableText("the PDF has no text layer (an image-only scan)")
        return PdfText(clean_glyphs("\n".join(texts)), "pdfplumber", layout)


def extract_pdf_file(path: Path, extractor: TextExtractor | None = None) -> PdfText:
    return (extractor or PdfplumberExtractor()).extract(path.read_bytes())


def extract_pdf_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Sandbox job: `{"path": ...}` in, `{"text", "method", "layout"}` out."""
    result = extract_pdf_file(Path(payload["path"]))
    return {"text": result.text, "method": result.method, "layout": asdict(result.layout)}
