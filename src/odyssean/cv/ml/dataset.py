"""Build per-CV training and evaluation records from the committed synthetic splits (EXP-018).

A record holds the parser's text (extractor A, the same text the rules see), its non-empty lines
with their character offsets, the layout line matched to each, the features and the labels
derived from the truth. Families are the generator families: the original set, held-out 1, 2 and
3 (and 4 when it exists). Nothing is downloaded; the PDFs are in `docs/evals`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from odyssean.cv.extract_pdf import extract_pdf_file
from odyssean.cv.ml.features import DocStats, doc_stats, document_features
from odyssean.cv.ml.labels import label_lines
from odyssean.cv.ml.layout import LayoutLine, align_lines, layout_lines

TRUTH_SUFFIX: Final = ".truth.json"
FAMILY_DIRS: Final[dict[str, str]] = {
    "original": "cv_parse",
    "h1": "heldout1/cv_parse",
    "h2": "heldout2/cv_parse",
    "h3": "heldout3/cv_parse",
    "h4": "heldout4/cv_parse",
}
PII_DIRS: Final[dict[str, str]] = {
    "original": "pii",
    "h1": "heldout1/pii",
    "h2": "heldout2/pii",
    "h3": "heldout3/pii",
    "h4": "heldout4/pii",
}


@dataclass
class DocRecord:
    """One CV: text, lines and offsets, matched layout, features and labels."""

    family: str
    template: str
    persona: str
    pdf: Path
    truth: dict[str, Any]
    text: str
    digest: str
    line_texts: list[str]
    line_starts: list[int]  # offset of each non-empty line's first character in `text`
    layout: list[LayoutLine | None]
    stats: DocStats
    features: list[dict[str, float]] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    @property
    def coverage(self) -> float:
        """Share of the non-empty lines that found their layout line."""
        return sum(line is not None for line in self.layout) / max(len(self.layout), 1)


def split_lines(text: str) -> tuple[list[str], list[int], list[int]]:
    """The non-empty lines of `text` (stripped), the offset of each raw line's start and the
    offset of its first non-space character."""
    texts: list[str] = []
    starts: list[int] = []
    inner: list[int] = []
    position = 0
    for raw in text.split("\n"):
        if raw.strip():
            texts.append(raw.strip())
            starts.append(position)
            inner.append(position + len(raw) - len(raw.lstrip()))
        position += len(raw) + 1
    return texts, starts, inner


def build_record(pdf: Path, truth: dict[str, Any], family: str) -> DocRecord:
    data = pdf.read_bytes()
    extracted = extract_pdf_file(pdf)
    texts, starts, _ = split_lines(extracted.text)
    pages = layout_lines(data)
    matched = align_lines(texts, pages)
    stats = doc_stats(pages)
    record = DocRecord(
        family=family,
        template=truth["template"],
        persona=truth["persona_id"],
        pdf=pdf,
        truth=truth,
        text=extracted.text,
        digest=hashlib.sha256(data).hexdigest(),
        line_texts=texts,
        line_starts=starts,
        layout=matched,
        stats=stats,
    )
    record.features = document_features(texts, matched, stats)
    record.labels = label_lines(texts, truth)
    return record


def load_family(root: Path, family: str) -> list[DocRecord]:
    """Every parseable CV of a family, sorted by file name (deterministic order)."""
    cvs = root / "docs" / "evals" / FAMILY_DIRS[family] / "cvs"
    records: list[DocRecord] = []
    for truth_path in sorted(cvs.glob(f"*{TRUTH_SUFFIX}")):
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        if truth.get("expected_parse") != "ok":
            continue
        pdf = truth_path.with_name(truth_path.name.removesuffix(TRUTH_SUFFIX) + ".pdf")
        records.append(build_record(pdf, truth, family))
    return records


def family_available(root: Path, family: str) -> bool:
    return (root / "docs" / "evals" / FAMILY_DIRS[family] / "cvs").is_dir()
