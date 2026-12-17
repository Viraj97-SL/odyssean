"""The EXP-019 results table: every arm, paired differences to BM25 and the best deterministic arm.

Differences are computed on the queries both arms have a value for, with the same resampling
seed for every arm, so they are paired (FR-16). An arm that was skipped or never run still has a
row with its reason (FR-21).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from odyssean.evals.experiments.retrieval_arms import ARM_NAMES, LLM_ARMS
from odyssean.evals.records import ArmRecord
from odyssean.evals.retrieval_runner import (
    COST_PER_1000,
    CPU_PER_1000,
    LATENCY_P50,
    LATENCY_P95,
    NDCG_METRIC,
)
from odyssean.evals.retrieval_stats import (
    DEFAULT_RESAMPLES,
    DEFAULT_SEED,
    Estimate,
    paired_difference,
)

BASELINE_ARM = "bm25"
NOT_RUN = "not run"


@dataclass(frozen=True)
class ArmRow:
    arm: str
    status: str  # ok | skipped | not run
    reason: str | None
    ndcg: Estimate | None
    vs_bm25: Estimate | None
    vs_best_deterministic: Estimate | None
    latency_p50_ms: Estimate | None = None
    latency_p95_ms: Estimate | None = None
    cost_per_1000: Estimate | None = None  # LLM dollars per 1,000 queries
    cpu_per_1000: Estimate | None = None  # compute proxy: CPU seconds per 1,000 queries


@dataclass(frozen=True)
class RetrievalReport:
    experiment: str
    rows: tuple[ArmRow, ...]
    best_deterministic: str | None
    resamples: int
    seed: int
    hardware_class: str | None = None


def _metric(record: ArmRecord, name: str) -> Estimate | None:
    for m in record.outcome.metrics:
        if m.name == name and m.value is not None:
            low = m.value if m.ci_low is None else m.ci_low
            high = m.value if m.ci_high is None else m.ci_high
            return Estimate(m.value, low, high, m.n)
    return None


def _paired(arm: ArmRecord, base: ArmRecord | None, seed: int, resamples: int) -> Estimate | None:
    if base is None or base.outcome.status != "ok" or arm.outcome.status != "ok":
        return None
    common = sorted(set(arm.outcome.per_query) & set(base.outcome.per_query))
    if not common:
        return None
    return paired_difference(
        [arm.outcome.per_query[q] for q in common],
        [base.outcome.per_query[q] for q in common],
        seed=seed,
        resamples=resamples,
    )


def best_deterministic_arm(records: dict[str, ArmRecord]) -> str | None:
    """The non-LLM arm with the highest mean nDCG@10 (ties: the earlier arm in table order)."""
    best: tuple[float, str] | None = None
    for name in ARM_NAMES:
        record = records.get(name)
        est = _metric(record, NDCG_METRIC) if record and name not in LLM_ARMS else None
        if est is not None and (best is None or est.value > best[0]):
            best = (est.value, name)
    return best[1] if best else None


def build_report(
    experiment: str,
    records: Sequence[ArmRecord],
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> RetrievalReport:
    by_arm = {r.manifest.arm: r for r in records}
    best_name = best_deterministic_arm(by_arm)
    base, best = by_arm.get(BASELINE_ARM), by_arm.get(best_name or "")
    rows: list[ArmRow] = []
    for name in ARM_NAMES:
        record = by_arm.get(name)
        if record is None:
            rows.append(ArmRow(name, NOT_RUN, "no record for this arm", None, None, None))
            continue
        vs_bm25 = _paired(record, base, seed, resamples) if name != BASELINE_ARM else None
        vs_best = _paired(record, best, seed, resamples) if name != best_name else None
        rows.append(
            ArmRow(
                name,
                record.outcome.status,
                record.outcome.reason,
                _metric(record, NDCG_METRIC),
                vs_bm25,
                vs_best,
                _metric(record, LATENCY_P50),
                _metric(record, LATENCY_P95),
                _metric(record, COST_PER_1000),
                _metric(record, CPU_PER_1000),
            )
        )
    hardware = sorted({r.manifest.hardware_class for r in records if r.outcome.status == "ok"})
    return RetrievalReport(
        experiment, tuple(rows), best_name, resamples, seed, ", ".join(hardware) or None
    )
