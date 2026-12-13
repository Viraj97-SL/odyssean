"""Name finding on the PII sets, and what a name model costs on text that holds no name (EXP-018).

Name recall and precision use the same span rules as `metrics pii`: a truth name is found when the
union of predicted `person_name` spans covers it whole, and a predicted span is a hit when it
touches a truth name. Arms: the rule pass alone (`Redactor()` with no detector), the spaCy PERSON
detector alone (no allowlist, no rules), and the product path rules plus detector
(`Redactor(detectors=[...])`, which also drops a model hit that sits wholly inside a lexicon
skill). `false_positive_cost` runs the detector over CV text and counts PERSON hits that touch a
company, institution, job title or skill the truth file names.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from odyssean.cv.ml.dataset import DocRecord
from odyssean.cv.ml.ner import SpacyPersonDetector
from odyssean.cv.sections import referee_ranges
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import PiiSpan, merge_spans

NAME: Final = "person_name"
SpanFinder = Callable[[str], list[PiiSpan]]


@dataclass
class NameTally:
    """Name counts of one arm on one set of documents.

    `recall` counts a truth name as found when the union of all the arm's spans covers it (a
    referee block covers a referee's name, as in `metrics pii`). `precision` is over the arm's
    `person_name` spans only, and `lenient_precision` also accepts a span that touches any truth
    entity (an address a model called a name is still redacted)."""

    docs: int = 0
    names: int = 0
    found: int = 0
    spans: int = 0
    span_hits: int = 0
    lenient_hits: int = 0
    trap_spans: int = 0
    stray: list[str] = field(default_factory=list)  # text of name spans that touch no truth name

    @property
    def recall(self) -> float:
        return self.found / self.names if self.names else 0.0

    @property
    def precision(self) -> float:
        return self.span_hits / self.spans if self.spans else 0.0

    @property
    def lenient_precision(self) -> float:
        return self.lenient_hits / self.spans if self.spans else 0.0


def _touches(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def score_names(docs: Sequence[dict[str, Any]], finder: SpanFinder) -> NameTally:
    tally = NameTally()
    for doc in docs:
        text = doc["text"]
        truth = [(e["start"], e["end"]) for e in doc["entities"] if e["type"] == NAME]
        every = [(e["start"], e["end"]) for e in doc["entities"]]
        traps = [(t["start"], t["end"]) for t in doc["traps"]]
        spans = finder(text)
        covering = merge_spans(spans)
        merged = merge_spans(s for s in spans if s.label == NAME)
        tally.docs += 1
        tally.names += len(truth)
        tally.found += sum(any(s.start <= a and b <= s.end for s in covering) for a, b in truth)
        for span in merged:
            where = (span.start, span.end)
            tally.spans += 1
            tally.lenient_hits += int(any(_touches(where, e) for e in every))
            if any(_touches(where, t) for t in truth):
                tally.span_hits += 1
                continue
            tally.stray.append(text[span.start : span.end])
            tally.trap_spans += int(any(_touches(where, t) for t in traps))
    return tally


def load_pii_docs(directory: Path) -> list[dict[str, Any]]:
    path = directory / "pii.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def name_finders() -> dict[str, SpanFinder]:
    """The three arms, as functions from text to spans."""
    detector = SpacyPersonDetector()
    rules = Redactor()
    both = Redactor(detectors=[detector])
    return {
        "rules": rules.spans,
        "ner alone": detector.detect,
        "rules + ner": both.spans,
    }


@dataclass
class CostRow:
    """PERSON hits on a class of non-name text."""

    mentions: int = 0
    tagged: int = 0
    examples: list[str] = field(default_factory=list)


def _occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    if len(needle) < 3:
        return []
    return [m.span() for m in re.finditer(re.escape(needle), text, re.IGNORECASE)]


def false_positive_cost(records: Sequence[DocRecord]) -> dict[str, CostRow]:
    """For each class of non-name text in the truth (employer, institution, job title, skill):
    how many of its mentions in the CV text a PERSON hit touches. Referee blocks are skipped."""
    detector = SpacyPersonDetector()
    rows = {k: CostRow() for k in ("employer", "institution", "job title", "skill")}
    rows["other (not in truth)"] = CostRow()
    for record in records:
        text = record.text
        skip = referee_ranges(text)
        name_words = (record.truth.get("identity", {}).get("name") or "").casefold().split()
        hits = [
            (s.start, s.end)
            for s in detector.detect(text)
            if not any(a <= s.start < b for a, b in skip)
            and not any(w in text[s.start : s.end].casefold() for w in name_words if len(w) > 2)
        ]
        known: list[tuple[int, int]] = []
        classes = (
            ("employer", [r["employer"] for r in record.truth["roles"]]),
            ("institution", [e["institution"] for e in record.truth["education"]]),
            ("job title", [r["title"] for r in record.truth["roles"]]),
            ("skill", list(record.truth["skills"])),
        )
        for kind, values in classes:
            for value in values:
                for span in _occurrences(text, value):
                    known.append(span)
                    rows[kind].mentions += 1
                    hit = next((h for h in hits if _touches(h, span)), None)
                    if hit is not None:
                        rows[kind].tagged += 1
                        if len(rows[kind].examples) < 5:
                            rows[kind].examples.append(text[hit[0] : hit[1]])
        stray = [h for h in hits if not any(_touches(h, k) for k in known)]
        rows["other (not in truth)"].mentions += 1
        rows["other (not in truth)"].tagged += len(stray)
        rows["other (not in truth)"].examples.extend(text[a:b] for a, b in stray[:2])
    return rows
