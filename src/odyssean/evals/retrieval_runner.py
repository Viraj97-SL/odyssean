"""Run one EXP-019 arm over a pair set and return its record (FR-15, FR-16).

An arm whose model is not installed becomes a skipped record with a typed reason; an arm that
needs a recording that does not exist aborts the run (see `evals.experiments.run`).
Nothing is downloaded.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from odyssean.evals.experiments.retrieval_arms import (
    Backends,
    ModelUnavailableError,
    RetrievalArm,
    build_arm,
)
from odyssean.evals.experiments.run import run_arm
from odyssean.evals.manifest import RunManifest
from odyssean.evals.pair_set import PairSet
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue
from odyssean.evals.retrieval_stats import (
    DEFAULT_RESAMPLES,
    DEFAULT_SEED,
    P50,
    P95,
    Estimate,
    estimate,
    percentile_estimate,
    query_ndcg,
)

NDCG_METRIC = "ndcg_at_10"
UNDEFINED_METRIC = "queries_without_relevant"
LATENCY_P50 = "latency_p50_ms"
LATENCY_P95 = "latency_p95_ms"
COST_PER_1000 = "cost_usd_per_1000_queries"
CPU_PER_1000 = "cpu_seconds_per_1000_queries"
CALLS_PER_1000 = "llm_calls_per_1000_queries"
PER_1000 = 1000.0
MS_PER_S = 1000.0
UNAVAILABLE_PREFIX = "model unavailable: "

Clock = Callable[[], float]
ManifestFactory = Callable[[dict[str, str], dict[str, str]], RunManifest]


def _scaled(name: str, est: Estimate, factor: float = 1.0) -> MetricValue:
    return MetricValue(
        name=name,
        value=est.value * factor,
        ci_low=est.low * factor,
        ci_high=est.high * factor,
        n=est.n,
    )


def _cost_metrics(
    latency_ms: list[float], cpu_s: list[float], usd: list[float], calls: list[float],
    seed: int, resamples: int,
) -> list[MetricValue]:  # fmt: skip
    """Latency percentiles and per-1,000-query cost and compute, each with its interval."""
    return [
        _scaled(LATENCY_P50, percentile_estimate(latency_ms, P50, seed=seed, resamples=resamples)),
        _scaled(LATENCY_P95, percentile_estimate(latency_ms, P95, seed=seed, resamples=resamples)),
        _scaled(COST_PER_1000, estimate(usd, seed=seed, resamples=resamples), PER_1000),
        _scaled(CPU_PER_1000, estimate(cpu_s, seed=seed, resamples=resamples), PER_1000),
        _scaled(CALLS_PER_1000, estimate(calls, seed=seed, resamples=resamples), PER_1000),
    ]


def measure_arm(
    arm: RetrievalArm,
    pairs: PairSet,
    *,
    seed: int,
    resamples: int,
    clock: Clock = time.perf_counter,
    cpu_clock: Clock = time.process_time,
) -> ArmOutcome:
    """nDCG@10, latency and cost per query with bootstrap intervals.

    Queries without a relevant item are excluded from nDCG (it is undefined there) and counted;
    they still count for latency and cost. Latency is wall time of `rank` for one query with the
    models already loaded; the compute proxy is process CPU seconds.
    """
    per_query: dict[str, float] = {}
    undefined = 0
    latency_ms: list[float] = []
    cpu_s: list[float] = []
    usd: list[float] = []
    calls: list[float] = []
    for query in pairs.queries:
        wall0, cpu0 = clock(), cpu_clock()
        run = arm.rank(query)
        latency_ms.append((clock() - wall0) * MS_PER_S)
        cpu_s.append(cpu_clock() - cpu0)
        usd.append(run.llm_cost_usd)
        calls.append(float(run.llm_calls))
        value = query_ndcg(query, run.ranked)
        if value is None:
            undefined += 1
        else:
            per_query[query.query_id] = value
    metrics = [MetricValue(name=UNDEFINED_METRIC, value=float(undefined), n=len(pairs.queries))]
    metrics += _cost_metrics(latency_ms, cpu_s, usd, calls, seed, resamples)
    if per_query:
        est = estimate(list(per_query.values()), seed=seed, resamples=resamples)
        metrics.insert(0, _scaled(NDCG_METRIC, est))
    return ArmOutcome(status="ok", metrics=metrics, per_query=per_query)


def run_retrieval_arm(
    name: str,
    pairs: PairSet,
    backends: Backends,
    make_manifest: ManifestFactory,
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
    clock: Clock = time.perf_counter,
    cpu_clock: Clock = time.process_time,
) -> ArmRecord:
    try:
        arm = build_arm(name, backends)
    except ModelUnavailableError as exc:
        skipped = ArmOutcome(status="skipped", reason=f"{UNAVAILABLE_PREFIX}{exc}", metrics=[])
        return run_arm(make_manifest({}, {}), lambda: skipped)
    manifest = make_manifest(arm.models(), arm.prompt_hashes())
    return run_arm(
        manifest,
        lambda: measure_arm(
            arm, pairs, seed=seed, resamples=resamples, clock=clock, cpu_clock=cpu_clock
        ),
    )
