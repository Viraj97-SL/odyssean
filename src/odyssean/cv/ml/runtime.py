"""The ML hooks the rule parser consults, built per document (EXP-018).

`MlHooks` implements `odyssean.cv.hooks.CvHooks` from up to three optional parts: a line
classifier (headings, and a veto on non-header lines that carry a date), a CRF header tagger
(title versus employer) and a name model. A part that is absent, or has no layout for a line,
abstains and the rule decides, so every arm is "the rules, with this part added".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from odyssean.cv.hooks import ABSTAIN, NOT_A_HEADING
from odyssean.cv.ml.crf_model import HeaderTagger
from odyssean.cv.ml.dataset import split_lines
from odyssean.cv.ml.features import doc_stats, document_features
from odyssean.cv.ml.layout import LayoutLine, align_lines, layout_lines
from odyssean.cv.ml.ner import header_person

HEADING_PREFIX: Final = "H_"
HEADING_MIN_PROB: Final = 0.5
VETO_MIN_PROB: Final = 0.8
VETO_CLASSES: Final = frozenset({"BULLET", "OTHER", "CONTACT", "NAME"})


class Classifier(Protocol):
    def predict_proba(self, rows: Sequence[dict[str, float]]) -> list[dict[str, float]]: ...


@dataclass(frozen=True)
class DocContext:
    """The classifier's view of one CV's text: per line, the class probabilities (None when the
    line found no layout), keyed by the line's offsets in the text the parser receives."""

    texts: list[str]
    probs: list[dict[str, float] | None]
    by_start: Mapping[int, int]


def context_from_features(
    text: str,
    layout: Sequence[LayoutLine | None],
    rows: Sequence[dict[str, float]],
    classifier: Classifier,
) -> DocContext:
    """Classify the lines of `text` whose features are `rows`; lines with no layout stay None."""
    texts, starts, inner = split_lines(text)
    kept = [i for i, line in enumerate(layout) if line is not None]
    scored = iter(classifier.predict_proba([rows[i] for i in kept]))
    probs: list[dict[str, float] | None] = [None] * len(texts)
    for i in kept:
        probs[i] = next(scored)
    by_start: dict[int, int] = {}
    for index, (raw_start, stripped_start) in enumerate(zip(starts, inner, strict=True)):
        by_start[raw_start] = index
        by_start.setdefault(stripped_start, index)
    return DocContext(texts, probs, by_start)


def build_context(text: str, pdf: bytes, classifier: Classifier) -> DocContext:
    """Lay out the PDF, align it to `text` and classify every line."""
    texts, _, _ = split_lines(text)
    pages = layout_lines(pdf)
    matched = align_lines(texts, pages)
    rows = document_features(texts, matched, doc_stats(pages))
    return context_from_features(text, matched, rows, classifier)


class MlHooks:
    """`CvHooks` from optional line, header and name models. All parts default to absent."""

    def __init__(
        self,
        context: DocContext | None = None,
        tagger: HeaderTagger | None = None,
        name_mode: str | None = None,
        *,
        heading_mode: str = "override",
        veto: bool = True,
    ) -> None:
        if heading_mode not in {"override", "add"}:
            raise ValueError("heading_mode must be 'override' or 'add'")
        self._context = context
        self._tagger = tagger
        self._name_mode = name_mode
        self._heading_mode = heading_mode
        self._veto = veto

    def _probs(self, line_start: int, line: str) -> dict[str, float] | None:
        if self._context is None:
            return None
        index = self._context.by_start.get(line_start)
        if index is None or self._context.texts[index] != line.strip():
            return None
        return self._context.probs[index]

    def heading(self, line_start: int, line: str) -> str:
        probs = self._probs(line_start, line)
        if probs is None:
            return ABSTAIN
        heads = {k: p for k, p in probs.items() if k.startswith(HEADING_PREFIX)}
        if sum(heads.values()) < HEADING_MIN_PROB:
            return NOT_A_HEADING if self._heading_mode == "override" else ABSTAIN
        return max(heads, key=lambda k: heads[k]).removeprefix(HEADING_PREFIX)

    def vetoes_anchor(self, line_start: int, line: str) -> bool:
        probs = self._probs(line_start, line)
        if probs is None or not self._veto:
            return False
        best = max(probs, key=lambda k: probs[k])
        return best in VETO_CLASSES and probs[best] >= VETO_MIN_PROB

    def title_first(self, header: str, first: str, second: str) -> bool | None:
        if self._tagger is None:
            return None
        return self._tagger.title_first(header, first, second)

    def header_name(self, lines: Sequence[str], rule_name: str | None) -> str | None:
        if self._name_mode is None:
            return rule_name
        found = header_person(lines)
        return found if self._name_mode == "ner" else (rule_name or found)
