"""`metrics cv-parse`: parser accuracy per CV template (FR-34, AC-34, C66).

Each synthetic CV in `docs/evals/cv_parse/cvs` has a PDF and a `.truth.json` rendered from the same
persona. The harness extracts text with pdfplumber in-process (no sandbox, no network), runs the
deterministic parser and compares the profile with the truth. Reported per template: field
accuracy (identity fields, and title, dates, degree and years of aligned roles and education),
F1 of the skill, role and education lists, hallucination rate (parsed items not in the truth) and
omission rate (truth items not parsed). Image-only scans must be refused, which is the one thing
scored for them. All counts are micro-averaged within a template.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from odyssean.cv.extract_pdf import extract_pdf_file
from odyssean.cv.parse import parse_cv_text
from odyssean.domain.errors import NoExtractableText, OdysseanError
from odyssean.metrics.functions import prf
from odyssean.metrics.regression import (
    Baseline,
    Regression,
    TemplateScores,
    find_regressions,
    render_regressions,
)
from odyssean.profile.models import CandidateProfile

CVS_DIR: Final = "cv_parse/cvs"
TRUTH_SUFFIX: Final = ".truth.json"
IDENTITY_FIELDS: Final = ("name", "email", "phone", "postcode", "address", "linkedin")
GATED: Final = (
    "field_accuracy",
    "skills_f1",
    "roles_f1",
    "education_f1",
    "hallucination_rate",
    "omission_rate",
    "scan_refused",
)
_SPACE: Final = re.compile(r"\s+")


def _norm(value: object) -> str:
    return _SPACE.sub("", str(value or "")).casefold()


@dataclass
class _Counts:
    """Micro counts for one template."""

    cvs: int = 0
    fields_right: int = 0
    fields_total: int = 0
    scans: int = 0
    scans_refused: int = 0
    lists: dict[str, list[int]] = field(
        default_factory=lambda: {k: [0, 0, 0] for k in ("skills", "roles", "education")}
    )  # per list: hits, extra (hallucinated), missed (omitted)

    def add_list(self, kind: str, truth: set[str], parsed: set[str]) -> None:
        tally = self.lists[kind]
        tally[0] += len(truth & parsed)
        tally[1] += len(parsed - truth)
        tally[2] += len(truth - parsed)


def _roles(profile: CandidateProfile) -> dict[str, dict[str, str]]:
    return {
        _norm(r.employer): {"title": _norm(r.title), "start": _norm(r.start), "end": _norm(r.end)}
        for r in profile.roles
    }


def _education(profile: CandidateProfile) -> dict[str, dict[str, str]]:
    return {
        _norm(e.institution): {
            "degree": _norm(e.degree),
            "start": _norm(e.start_year),
            "end": _norm(e.end_year),
        }
        for e in profile.education
    }


def _score_pairs(
    truth: dict[str, dict[str, str]], parsed: dict[str, dict[str, str]], counts: _Counts
) -> None:
    for key, wanted in truth.items():
        got = parsed.get(key, {})
        counts.fields_total += len(wanted)
        counts.fields_right += sum(1 for k, v in wanted.items() if got.get(k) == v)


def _score_cv(truth: dict[str, Any], profile: CandidateProfile, counts: _Counts) -> None:
    identity = truth.get("identity", {})
    for name in IDENTITY_FIELDS:
        if name in identity:
            counts.fields_total += 1
            counts.fields_right += int(
                _norm(getattr(profile.identity, name)) == _norm(identity[name])
            )
    t_roles = {
        _norm(r["employer"]): {
            "title": _norm(r["title"]),
            "start": _norm(r["start"]),
            "end": _norm(r["end"]),
        }
        for r in truth["roles"]
    }
    t_edu = {
        _norm(e["institution"]): {
            "degree": _norm(e["degree"]),
            "start": _norm(e["start_year"]),
            "end": _norm(e["end_year"]),
        }
        for e in truth["education"]
    }
    _score_pairs(t_roles, _roles(profile), counts)
    _score_pairs(t_edu, _education(profile), counts)
    counts.add_list(
        "skills",
        {_norm(s) for s in truth["skills"]},
        {_norm(s.skill.label) for s in profile.skills},
    )
    counts.add_list("roles", set(t_roles), set(_roles(profile)))
    counts.add_list("education", set(t_edu), set(_education(profile)))


def _parse(pdf: Path) -> CandidateProfile:
    extracted = extract_pdf_file(pdf)
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    return parse_cv_text(extracted.text, source_file_hash=digest, parse_method=extracted.method)


def _f1(hits: int, extra: int, missed: int) -> float:
    return prf(hits, extra, missed).f1 or 0.0


def _rate(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _scores(counts: _Counts) -> TemplateScores:
    metrics: dict[str, float] = {}
    if counts.scans:
        metrics["scan_refused"] = counts.scans_refused / counts.scans
    if counts.cvs:
        lists = counts.lists
        extra = sum(t[1] for t in lists.values())
        missed = sum(t[2] for t in lists.values())
        hits = sum(t[0] for t in lists.values())
        metrics |= {
            "field_accuracy": _rate(counts.fields_right, counts.fields_total),
            "skills_f1": _f1(*lists["skills"]),
            "roles_f1": _f1(*lists["roles"]),
            "education_f1": _f1(*lists["education"]),
            "hallucination_rate": _rate(extra, hits + extra),
            "omission_rate": _rate(missed, hits + missed),
        }
    return TemplateScores(
        n=counts.cvs + counts.scans, metrics={k: round(v, 6) for k, v in metrics.items()}
    )


class CvParseReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    cvs: int
    templates: dict[str, TemplateScores]
    overall: TemplateScores
    notes: list[str]

    def check(self, baseline: Baseline) -> list[Regression]:
        return find_regressions({**self.templates, "overall": self.overall}, baseline)

    def render(self, failures: list[Regression] | None = None) -> str:
        lines = [
            f"CV parse evaluation: {self.cvs} synthetic CVs (ground truth known by construction)",
            *self.notes,
        ]
        for name, scores in [*self.templates.items(), ("overall", self.overall)]:
            body = ", ".join(f"{k} {v:.3f}" for k, v in scores.metrics.items())
            lines.append(f"- {name} (n={scores.n}): {body}")
        if failures is not None:
            lines.append(render_regressions(failures))
        return "\n".join(lines)


def _truth_files(root: Path) -> Iterable[Path]:
    return sorted((root / CVS_DIR).glob(f"*{TRUTH_SUFFIX}"))


def run_cv_parse_eval(root: Path) -> CvParseReport:
    """Score every CV under `root/cv_parse/cvs`; raises `FileNotFoundError` when there are none."""
    files = list(_truth_files(root))
    if not files:
        raise FileNotFoundError("no cv_parse CVs under the golden-set directory")
    per: dict[str, _Counts] = defaultdict(_Counts)
    notes: list[str] = []
    for truth_path in files:
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        counts = per[truth["template"]]
        pdf = truth_path.with_name(truth_path.name.removesuffix(TRUTH_SUFFIX) + ".pdf")
        try:
            profile = _parse(pdf)
        except NoExtractableText:
            counts.scans += 1
            counts.scans_refused += int(truth["expected_parse"] == "no_extractable_text")
            continue
        except OdysseanError:
            notes.append(f"{pdf.name}: extraction failed (counted as all fields wrong)")
            profile = None
        if truth["expected_parse"] != "ok":
            counts.scans += 1  # parsed text from a file that should have been refused
            continue
        counts.cvs += 1
        _score_cv(truth, profile or _empty(), counts)
    total = _Counts()
    for c in per.values():
        total.cvs += c.cvs
        total.fields_right += c.fields_right
        total.fields_total += c.fields_total
        total.scans += c.scans
        total.scans_refused += c.scans_refused
        for kind, tally in c.lists.items():
            for i, v in enumerate(tally):
                total.lists[kind][i] += v
    return CvParseReport(
        cvs=len(files),
        templates={k: _scores(v) for k, v in sorted(per.items())},
        overall=_scores(total),
        notes=notes,
    )


def _empty() -> CandidateProfile:
    return CandidateProfile(profile_id="empty", parse_method="none", source_file_hash="0" * 64)
