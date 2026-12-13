"""`metrics match`: ranking quality on the graded posting pools (FR-33, AC-33, C64).

For each persona the CV is parsed and redacted into a `ScoringView`, the persona's posting pool is
loaded into a throwaway jobs database and ranked by the real orchestrator (`match_arena`). The
ranking is scored against the grades with nDCG@10, P@10, Recall@50 and MAP; 95% bootstrap CIs
resample the postings (seeded). A second arm, BM25 only (skill coverage off), is ranked on the same
postings and compared with a paired bootstrap on the same resamples. A frozen silver set under
`docs/evals/match` (manifest, kappa, PABAK) is used when it exists; until then the synthetic sanity
pools, whose grades are known by construction, are scored and the report says so. The gate fails
when nDCG@10 is below the committed baseline minus the tolerance.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from odyssean.config.settings import MatchingSettings
from odyssean.domain.errors import OdysseanError
from odyssean.metrics.baseline_models import SILVER_STATEMENT, AgreementRow
from odyssean.metrics.datasets import LoadedSet, load_sets
from odyssean.metrics.fairness import load_variants, standard_view
from odyssean.metrics.golden import GoldenItem
from odyssean.metrics.match_arena import match_arena
from odyssean.metrics.ranking import (
    Judged,
    average_precision,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)
from odyssean.profile.models import ScoringView

STAGE: Final = "match"
WINDOW: Final = 50
DEFAULT_RESAMPLES: Final = 500
CI_TAIL: Final = 0.025
DEFAULT_TOLERANCE: Final = 0.02
METRIC_NAMES: Final = ("ndcg@10", "p@10", "recall@50", "map")
BM25_ONLY: Final = MatchingSettings(fusion_rerank_weight=1.0, fusion_coverage_weight=0.0)
SANITY_NOTE: Final = (
    "No frozen silver set exists for matching yet (C11), so the synthetic sanity pools were "
    "scored; their grades are known by construction and are not AI labels. kappa and PABAK are "
    "not available."
)


class MatchEvalError(OdysseanError):
    """The match harness cannot run: a missing set or a persona without a CV."""


class MetricValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    value: float
    ci95: tuple[float, float] | None


class PairedDelta(BaseModel):
    """Current arm minus the baseline arm, with a paired bootstrap CI and one-sided p-value."""

    model_config = ConfigDict(frozen=True)

    name: str
    delta: float
    ci95: tuple[float, float]
    p_value: float


class GateBaseline(BaseModel):
    """The committed baseline: nDCG@10 and the tolerance below which the gate fails."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ndcg_at_10: float
    tolerance: float = DEFAULT_TOLERANCE


class GateResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    passed: bool
    ndcg_at_10: float
    floor: float


class MatchEvalReport(BaseModel):
    """What `metrics match` measured; it has no timestamp, so equal inputs give equal JSON."""

    model_config = ConfigDict(frozen=True)

    label_source: str
    statement: str
    notes: list[str]
    seed: int
    resamples: int
    personas: int
    postings: int
    arm: str
    baseline_arm: str
    degraded_reasons: list[str]
    metrics: list[MetricValue]
    baseline_metrics: list[MetricValue]
    paired: list[PairedDelta]
    llm_calls: int
    llm_cost_usd: float
    agreement: AgreementRow | None

    def check(self, baseline: GateBaseline) -> GateResult:
        value = next(m.value for m in self.metrics if m.name == "ndcg@10")
        floor = round(baseline.ndcg_at_10 - baseline.tolerance, 12)
        return GateResult(passed=value >= floor, ndcg_at_10=value, floor=floor)

    def render(self, gate: GateResult | None = None) -> str:
        lines = [
            "Match evaluation (vs silver labels)",
            self.statement,
            *self.notes,
            f"seed {self.seed}, {self.resamples} bootstrap resamples, {self.personas} personas, "
            f"{self.postings} postings; arm: {self.arm}",
        ]
        if self.degraded_reasons:
            lines.append("degraded: " + "; ".join(self.degraded_reasons))
        for m in self.metrics:
            ci = f" (95% CI {m.ci95[0]:.3f} to {m.ci95[1]:.3f})" if m.ci95 else ""
            lines.append(f"- {m.name}: {m.value:.3f}{ci}")
        lines.append(f"- LLM calls: {self.llm_calls}, cost: ${self.llm_cost_usd:.4f}")
        lines.append(f"Paired against {self.baseline_arm} (positive = {self.arm} better):")
        for p in self.paired:
            lines.append(
                f"- {p.name}: delta {p.delta:+.3f} (95% CI {p.ci95[0]:+.3f} to {p.ci95[1]:+.3f}), "
                f"one-sided p {p.p_value:.3f}"
            )
        if self.agreement:
            lines.append(
                f"Label agreement (manifest): kappa {self.agreement.kappa:.3f}, "
                f"PABAK {self.agreement.pabak:.3f}"
            )
        else:
            lines.append("Label agreement: kappa and PABAK not available (no frozen manifest)")
        if gate:
            verdict = "PASS" if gate.passed else "FAIL"
            lines.append(f"Gate: {verdict} (nDCG@10 {gate.ndcg_at_10:.3f}, floor {gate.floor:.3f})")
        return "\n".join(lines)


# -- data -------------------------------------------------------------------------------------


def _pools(items: Sequence[GoldenItem]) -> dict[str, list[GoldenItem]]:
    pools: dict[str, list[GoldenItem]] = defaultdict(list)
    for item in items:
        pools[str(item.input["persona_id"])].append(item)
    return dict(sorted(pools.items()))


def _persona_views(root: Path) -> dict[str, ScoringView]:
    baselines = {v.base_id: v for v in load_variants(root) if v.varies == "baseline"}
    return {pid: standard_view(v.text) for pid, v in baselines.items()}


def _choose_set(root: Path) -> tuple[LoadedSet, AgreementRow | None, list[str]]:
    sets = load_sets(root)
    silver = sets.find(STAGE, "silver")
    if silver is not None:
        row = next((a for a in sets.agreement if a.stage == STAGE), None)
        return silver, row, []
    sanity = sets.find(STAGE, "sanity")
    if sanity is None:
        raise MatchEvalError(f"no match set (sanity or silver) under {root.name}")
    return sanity, None, [SANITY_NOTE]


# -- scoring ----------------------------------------------------------------------------------


class _Row(BaseModel):
    model_config = ConfigDict(frozen=True)

    persona: str
    grade: int
    ranks: tuple[int | None, ...]  # one per arm


def _arm_metrics(rows: Sequence[_Row], arm: int) -> dict[str, float]:
    """Mean over personas of each metric; a persona where it is undefined is left out."""
    by_persona: dict[str, list[Judged]] = defaultdict(list)
    for row in rows:
        by_persona[row.persona].append((row.ranks[arm], row.grade))
    funcs: dict[str, Callable[[list[Judged]], float | None]] = {
        "ndcg@10": lambda j: ndcg_at_k(j, 10),
        "p@10": lambda j: precision_at_k(j, 10),
        "recall@50": lambda j: recall_at_k(j, WINDOW),
        "map": average_precision,
    }
    out: dict[str, float] = {}
    for name, func in funcs.items():
        values = [v for v in (func(_renumbered(j)) for j in by_persona.values()) if v is not None]
        out[name] = sum(values) / len(values) if values else 0.0
    return out


def _renumbered(items: list[Judged]) -> list[Judged]:
    """Close the gaps a resample leaves in the ranks (duplicates keep their relative order)."""
    ordered = sorted((i for i in items if i[0] is not None), key=lambda i: i[0] or 0)
    ranks = {id(item): n for n, item in enumerate(ordered, start=1)}
    return [(ranks.get(id(item)), item[1]) for item in items]


def _quantiles(draws: list[float]) -> tuple[float, float]:
    ordered = sorted(draws)
    low = ordered[int(CI_TAIL * (len(ordered) - 1))]
    high = ordered[round((1 - CI_TAIL) * (len(ordered) - 1))]
    return low, high


def _bootstrap(
    rows: Sequence[_Row], seed: int, resamples: int
) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
    """Metric draws for arm 0 and arm 1 over the same postings resamples."""
    rng = random.Random(seed)  # noqa: S311 - a seeded resampler, not security
    cur: dict[str, list[float]] = {n: [] for n in METRIC_NAMES}
    base: dict[str, list[float]] = {n: [] for n in METRIC_NAMES}
    for _ in range(resamples):
        draw = [rows[rng.randrange(len(rows))] for _ in rows]
        for arm, sink in ((0, cur), (1, base)):
            for name, value in _arm_metrics(draw, arm).items():
                sink[name].append(value)
    return cur, base


def _metric_values(point: dict[str, float], draws: dict[str, list[float]]) -> list[MetricValue]:
    out: list[MetricValue] = []
    for name in METRIC_NAMES:
        ci = _quantiles(draws[name]) if draws[name] else None
        if ci is not None:
            ci = (min(ci[0], point[name]), max(ci[1], point[name]))
        out.append(MetricValue(name=name, value=point[name], ci95=ci))
    return out


def _paired(
    point: tuple[dict[str, float], dict[str, float]],
    draws: tuple[dict[str, list[float]], dict[str, list[float]]],
) -> list[PairedDelta]:
    out: list[PairedDelta] = []
    for name in METRIC_NAMES:
        deltas = [a - b for a, b in zip(draws[0][name], draws[1][name], strict=True)]
        delta = point[0][name] - point[1][name]
        low, high = _quantiles(deltas)
        p = sum(1 for d in deltas if d <= 0) / len(deltas)
        out.append(
            PairedDelta(name=name, delta=delta, ci95=(min(low, delta), max(high, delta)), p_value=p)
        )
    return out


def _rank_pool(
    persona: str, view: ScoringView, pool: list[GoldenItem]
) -> tuple[list[_Row], int, float, list[str]]:
    with match_arena(pool) as arena:
        current = arena.rank(view, top=WINDOW)
        baseline = arena.rank(view, top=WINDOW, settings=BM25_ONLY)
    ranks = []
    for outcome in (current, baseline):
        ranks.append({m.job_id: m.rank for m in outcome.matches})
    rows = [
        _Row(
            persona=persona,
            grade=int(item.labels["grade"]),
            ranks=tuple(r.get(arena.job_ids.get(item.item_id, ""), None) for r in ranks),
        )
        for item in pool
    ]
    llm = current.manifest["llm"]
    reasons = list(current.manifest.get("stages", []))
    degraded = [f"{s['stage']}: {s['reason']}" for s in reasons if s["status"] == "degraded"]
    return rows, int(llm["calls"]), float(llm["cost_usd"]), degraded


def run_match_eval(root: Path, *, seed: int, resamples: int = DEFAULT_RESAMPLES) -> MatchEvalReport:
    """Score the match set under `root` (a `docs/evals` directory); raises `MatchEvalError`."""
    chosen, agreement, notes = _choose_set(root)
    views = _persona_views(root)
    rows: list[_Row] = []
    calls = 0
    cost = 0.0
    degraded: list[str] = []
    for persona, pool in _pools(chosen.items).items():
        if persona not in views:
            raise MatchEvalError(f"no CV for persona {persona}")
        got, n_calls, spent, reasons = _rank_pool(persona, views[persona], pool)
        rows += got
        calls += n_calls
        cost += spent
        degraded = sorted(set(degraded) | set(reasons))
    point = (_arm_metrics(rows, 0), _arm_metrics(rows, 1))
    draws = _bootstrap(rows, seed, resamples)
    return MatchEvalReport(
        label_source=chosen.kind,
        statement=SILVER_STATEMENT,
        notes=notes,
        seed=seed,
        resamples=resamples,
        personas=len({r.persona for r in rows}),
        postings=len(rows),
        arm="default (BM25 + skill coverage)",
        baseline_arm="BM25 only",
        degraded_reasons=degraded,
        metrics=_metric_values(point[0], draws[0]),
        baseline_metrics=_metric_values(point[1], draws[1]),
        paired=_paired(point, draws),
        llm_calls=calls,
        llm_cost_usd=round(cost, 6),
        agreement=agreement,
    )
