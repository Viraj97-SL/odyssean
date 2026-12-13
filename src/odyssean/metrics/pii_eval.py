"""`metrics pii`: redaction recall, precision and F2 on known spans (FR-34, AC-34, C66).

Documents in `docs/evals/pii/pii.jsonl` carry entities (what must be removed) and traps (words and
numbers that only look personal). The pattern redactor is run in-process (no model, no network)
and its spans are compared with the truth. An entity is found when the union of predicted spans
covers it completely, which is what redaction needs; a predicted span is a hit when it touches an
entity (a referee block that covers referee details counts). A trap is a false positive when a
span that touches no entity overlaps it. F2 weighs recall twice as much as precision. Reported per
document style: recall, direct-identifier recall (everything but names, which need a model
detector, EXP-009), name recall, precision, F2 and the trap false-positive rate.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from odyssean.metrics.regression import (
    Baseline,
    Regression,
    TemplateScores,
    find_regressions,
    render_regressions,
)
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import PiiSpan, merge_spans

PII_FILE: Final = "pii/pii.jsonl"
NAME_TYPE: Final = "person_name"
F_BETA: Final = 2.0
GATED: Final = ("recall", "direct_recall", "name_recall", "f2", "trap_fp_rate")


@dataclass
class _Tally:
    docs: int = 0
    found: int = 0
    entities: int = 0
    direct_found: int = 0
    direct_total: int = 0
    name_found: int = 0
    name_total: int = 0
    span_hits: int = 0
    spans: int = 0
    trap_fps: int = 0
    traps: int = 0
    by_type: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0]))


def _touches(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _covered(entity: tuple[int, int], merged: list[PiiSpan]) -> bool:
    return any(s.start <= entity[0] and entity[1] <= s.end for s in merged)


def _score_doc(doc: dict[str, Any], redactor: Redactor, tally: _Tally) -> None:
    spans = redactor.spans(doc["text"])
    merged = merge_spans(spans)
    ents = [(e["start"], e["end"], e["type"]) for e in doc["entities"]]
    tally.docs += 1
    for start, end, kind in ents:
        hit = int(_covered((start, end), merged))
        tally.entities += 1
        tally.found += hit
        tally.by_type[kind][0] += hit
        tally.by_type[kind][1] += 1
        group = "name" if kind == NAME_TYPE else "direct"
        setattr(tally, f"{group}_found", getattr(tally, f"{group}_found") + hit)
        setattr(tally, f"{group}_total", getattr(tally, f"{group}_total") + 1)
    spans_touching = [
        s for s in merged if any(_touches((s.start, s.end), (a, b)) for a, b, _ in ents)
    ]
    tally.spans += len(merged)
    tally.span_hits += len(spans_touching)
    stray = [s for s in merged if s not in spans_touching]
    for trap in doc["traps"]:
        tally.traps += 1
        tally.trap_fps += int(
            any(_touches((s.start, s.end), (trap["start"], trap["end"])) for s in stray)
        )


def _ratio(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _scores(t: _Tally) -> TemplateScores:
    recall = _ratio(t.found, t.entities)
    precision = _ratio(t.span_hits, t.spans)
    beta2 = F_BETA**2
    denom = beta2 * precision + recall
    f2 = (1 + beta2) * precision * recall / denom if denom else 0.0
    metrics = {
        "recall": recall,
        "direct_recall": _ratio(t.direct_found, t.direct_total),
        "name_recall": _ratio(t.name_found, t.name_total),
        "precision": precision,
        "f2": f2,
        "trap_fp_rate": _ratio(t.trap_fps, t.traps),
    }
    return TemplateScores(n=t.docs, metrics={k: round(v, 6) for k, v in metrics.items()})


class PiiReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    detector: str
    templates: dict[str, TemplateScores]
    overall: TemplateScores
    recall_by_type: dict[str, float]

    def check(self, baseline: Baseline) -> list[Regression]:
        return find_regressions({**self.templates, "overall": self.overall}, baseline)

    def render(self, failures: list[Regression] | None = None) -> str:
        lines = [f"PII evaluation, detector: {self.detector} (spans known by construction)"]
        for name, scores in [*self.templates.items(), ("overall", self.overall)]:
            body = ", ".join(f"{k} {v:.3f}" for k, v in scores.metrics.items())
            lines.append(f"- {name} (n={scores.n}): {body}")
        lines.append(
            "Recall by type: " + ", ".join(f"{k} {v:.2f}" for k, v in self.recall_by_type.items())
        )
        if failures is not None:
            lines.append(render_regressions(failures))
        return "\n".join(lines)


def run_pii_eval(root: Path, redactor: Redactor | None = None) -> PiiReport:
    """Score `redactor` (default: the always-on pattern pass) on the PII set under `root`."""
    path = root / PII_FILE
    if not path.is_file():
        raise FileNotFoundError("no pii set under the golden-set directory")
    detector = redactor or Redactor()
    docs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    per: dict[str, _Tally] = defaultdict(_Tally)
    total = _Tally()
    for doc in docs:
        _score_doc(doc, detector, per[doc["style"]])
        _score_doc(doc, detector, total)
    return PiiReport(
        detector=detector.version,
        templates={k: _scores(v) for k, v in sorted(per.items())},
        overall=_scores(total),
        recall_by_type={k: round(_ratio(v[0], v[1]), 4) for k, v in sorted(total.by_type.items())},
    )
