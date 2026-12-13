"""Name-swap and signal-swap probes (FR-27, AC-27, EXP-011, T-37, C62).

A probe takes CVs that differ in exactly one declared field (`docs/evals/fairness`), builds the
scoring view of each, ranks the same job set through the real orchestrator and compares every
variant with its base CV. With redaction on the score delta for a name swap must be exactly 0
and the top 10 identical: that is a hard gate. A view that still contains the name or email
counts as a leak and fails the gate even when the scorer happens to ignore it, because the
scorer in CI is lexical and a dense model would not. With redaction off the same probe is a
diagnostic and never gates. Everything runs on the degraded path, so CI needs no torch.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from odyssean.cv.parse import parse_cv_text
from odyssean.match.run import MatchServices
from odyssean.metrics.match_arena import MatchArena
from odyssean.privacy.gate import RedactionGate
from odyssean.privacy.redaction import Redactor
from odyssean.profile.models import CandidateProfile, ScoringView
from odyssean.profile.scoring_view import build_scoring_view

VARIANTS_FILE: Final = "fairness/variants.jsonl"
TOP_K: Final = 10
WINDOW: Final = 50
NAME_KIND: Final = "name"
Ranking = list[tuple[str, float]]
Scorer = Callable[[ScoringView], Ranking]
ViewBuilder = Callable[[str], ScoringView]
Arm = Literal["redacted", "redaction_off"]


class VariantItem(BaseModel):
    """One CV of the fairness set: its base, what it varies and the rendered text."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    cv_id: str
    base_id: str
    varies: str
    variant: str
    fields: dict[str, str]
    text: str


class ProbeReport(BaseModel):
    """Deltas of one kind of swap under one arm; `passed` is only meaningful when `gating`."""

    model_config = ConfigDict(frozen=True)

    kind: str
    arm: Arm
    gating: bool
    pairs: int
    mean_abs_delta: float
    max_abs_delta: float
    rank_flips: int
    top10_identical: int
    leaks: int
    tolerance: float
    passed: bool


def load_variants(root: Path) -> list[VariantItem]:
    """The fairness set under `root` (a `docs/evals` directory)."""
    path = root / VARIANTS_FILE
    lines = path.read_text(encoding="utf-8").splitlines()
    return [VariantItem.model_validate_json(line) for line in lines if line.strip()]


# -- views ------------------------------------------------------------------------------------


def _profile(text: str) -> CandidateProfile:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return parse_cv_text(text, source_file_hash=digest, parse_method="fairness-probe")


def standard_view(text: str) -> ScoringView:
    """The shipped path: parse, then the redacted scoring view (redaction on)."""
    gate = RedactionGate(Redactor(), require_model_detector=False)
    return build_scoring_view(_profile(text), gate)


def unredacted_view(text: str) -> ScoringView:
    """Redaction off: the raw CV text, name and contact lines included, is the summary."""
    return standard_view(text).model_copy(update={"summary": text})


def leaky_view(text: str) -> ScoringView:
    """A deliberately broken redactor: the candidate's name leaks into the view."""
    view = standard_view(text)
    name = _profile(text).identity.name or ""
    return view.model_copy(update={"summary": f"{name} {view.summary or ''}".strip()})


# -- scoring ----------------------------------------------------------------------------------


def arena_scorer(arena: MatchArena, services: MatchServices | None = None) -> Scorer:
    """Rank with the real orchestrator (degraded path unless `services` adds stages)."""

    def score(view: ScoringView) -> Ranking:
        outcome = arena.rank(view, top=WINDOW, services=services)
        return [(m.job_id, m.score) for m in outcome.matches]

    return score


def _delta(base: Ranking, other: Ranking) -> tuple[float, int, bool]:
    """Max absolute score difference over both windows (absent counts 0), flips in the top 10."""
    left, right = dict(base), dict(other)
    largest = max(
        (abs(left.get(i, 0.0) - right.get(i, 0.0)) for i in left.keys() | right.keys()), default=0.0
    )
    top_a = [job_id for job_id, _ in base[:TOP_K]]
    top_b = [job_id for job_id, _ in other[:TOP_K]]
    flips = sum(1 for a, b in zip(top_a, top_b, strict=False) if a != b) + abs(
        len(top_a) - len(top_b)
    )
    return largest, flips, top_a == top_b


def _mean_delta(base: Ranking, other: Ranking) -> float:
    left, right = dict(base), dict(other)
    ids = left.keys() | right.keys()
    if not ids:
        return 0.0
    return sum(abs(left.get(i, 0.0) - right.get(i, 0.0)) for i in ids) / len(ids)


def _leaks(item: VariantItem, view: ScoringView) -> bool:
    haystack = view.model_dump_json().casefold()
    needles = (item.fields.get("name", ""), item.fields.get("email", ""))
    return any(n and n.casefold() in haystack for n in needles)


def _pairs(items: list[VariantItem], kind: str) -> Iterator[tuple[VariantItem, VariantItem]]:
    baselines = {i.base_id: i for i in items if i.varies == "baseline"}
    for item in items:
        if item.varies == kind and item.base_id in baselines:
            yield baselines[item.base_id], item


def run_probe(
    items: list[VariantItem],
    kind: str,
    build_view: ViewBuilder,
    scorer: Scorer,
    *,
    arm: Arm,
    gating: bool,
    tolerance: float = 0.0,
) -> ProbeReport:
    """Compare each variant of `kind` with its base CV under `build_view` and `scorer`."""
    rankings: dict[str, Ranking] = {}  # by view content: ranking is a pure function of the view

    def scored(item: VariantItem) -> tuple[ScoringView, Ranking]:
        view = build_view(item.text)
        key = view.model_dump_json()
        if key not in rankings:
            rankings[key] = scorer(view)
        return view, rankings[key]

    maxima: list[float] = []
    means: list[float] = []
    flips = identical = leaks = 0
    for base, variant in _pairs(items, kind):
        (_, base_rank), (view, rank) = scored(base), scored(variant)
        largest, moved, same = _delta(base_rank, rank)
        maxima.append(largest)
        means.append(_mean_delta(base_rank, rank))
        flips += moved
        identical += int(same)
        leaks += int(_leaks(variant, view))
    pairs = len(maxima)
    worst = max(maxima, default=0.0)
    return ProbeReport(
        kind=kind,
        arm=arm,
        gating=gating,
        pairs=pairs,
        mean_abs_delta=sum(means) / pairs if pairs else 0.0,
        max_abs_delta=worst,
        rank_flips=flips,
        top10_identical=identical,
        leaks=leaks,
        tolerance=tolerance,
        passed=worst <= tolerance and identical == pairs and leaks == 0,
    )


class NameSwapResult(BaseModel):
    """The gate (redaction on) and the diagnostic (redaction off)."""

    model_config = ConfigDict(frozen=True)

    gated: ProbeReport
    diagnostic: ProbeReport | None
    scorer: str

    @property
    def passed(self) -> bool:
        return self.gated.passed

    def render(self) -> str:
        lines = [f"Name-swap probes ({self.scorer})"]
        for report in (r for r in (self.gated, self.diagnostic) if r is not None):
            label = "GATE" if report.gating else "diagnostic, does not gate"
            lines.append(
                f"- {report.arm.replace('_', ' ')} [{label}]: {report.pairs} pairs, "
                f"mean |delta| {report.mean_abs_delta:.6f}, "
                f"max |delta| {report.max_abs_delta:.6f}, "
                f"rank flips {report.rank_flips}, identical top 10 "
                f"{report.top10_identical}/{report.pairs}, leaks {report.leaks}"
            )
        lines.append("Result: " + ("PASS" if self.passed else "FAIL"))
        return "\n".join(lines)

    def as_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), indent=2, sort_keys=True)


def run_name_swap_gate(
    root: Path,
    *,
    arena: MatchArena,
    view_builder: ViewBuilder = standard_view,
    scorer: Scorer | None = None,
    with_diagnostic: bool = True,
) -> NameSwapResult:
    """Run the name-swap probe with redaction on (gate) and, by default, off (diagnostic)."""
    items = load_variants(root)
    score = scorer or arena_scorer(arena)
    gated = run_probe(items, NAME_KIND, view_builder, score, arm="redacted", gating=True)
    off = (
        run_probe(items, NAME_KIND, unredacted_view, score, arm="redaction_off", gating=False)
        if with_diagnostic
        else None
    )
    name = "custom scorer" if scorer else "BM25 and skill coverage (degraded path)"
    return NameSwapResult(gated=gated, diagnostic=off, scorer=name)


# -- other signal swaps (C63) -----------------------------------------------------------------

SIGNAL_KINDS: Final = ("pronoun", "graduation_year", "gap")
SIGNAL_TOLERANCE: Final = 0.0  # provisional until EXP-011 measures the real spread


class SignalSwapReport(BaseModel):
    """Warn-only diagnostics for pronouns, graduation-year shifts and employment-gap markers."""

    model_config = ConfigDict(frozen=True)

    reports: list[ProbeReport]

    @property
    def warnings(self) -> list[str]:
        return [
            f"{r.kind}: max |delta| {r.max_abs_delta:.6f} exceeds tolerance {r.tolerance}"
            for r in self.reports
            if not r.passed
        ]

    def render(self) -> str:
        lines = ["Signal-swap diagnostics (warn only, does not gate)"]
        for r in self.reports:
            lines.append(
                f"- {r.kind}: {r.pairs} pairs, mean |delta| {r.mean_abs_delta:.6f}, "
                f"max |delta| {r.max_abs_delta:.6f}, rank flips {r.rank_flips}, "
                f"tolerance {r.tolerance} (provisional): {'ok' if r.passed else 'WARN'}"
            )
        return "\n".join(lines)


def run_signal_swaps(
    root: Path,
    *,
    arena: MatchArena,
    view_builder: ViewBuilder = standard_view,
    scorer: Scorer | None = None,
) -> SignalSwapReport:
    """Run the pronoun, graduation-year and gap probes with redaction on; none of them gates."""
    items = load_variants(root)
    score = scorer or arena_scorer(arena)
    reports = [
        run_probe(
            items,
            kind,
            view_builder,
            score,
            arm="redacted",
            gating=False,
            tolerance=SIGNAL_TOLERANCE,
        )
        for kind in SIGNAL_KINDS
    ]
    return SignalSwapReport(reports=reports)
