"""Run one EXP-019 arm over a pair set and return its record (FR-15, FR-16).

An arm whose model is not installed becomes a skipped record with a typed reason; an arm that
needs a recording that does not exist aborts the run (see `evals.run`). Nothing is downloaded.
"""

from __future__ import annotations

from collections.abc import Callable

from odyssean.evals.manifest import RunManifest
from odyssean.evals.pair_set import PairSet
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue
from odyssean.evals.retrieval_arms import (
    Backends,
    ModelUnavailableError,
    RetrievalArm,
    build_arm,
)
from odyssean.evals.retrieval_stats import (
    DEFAULT_RESAMPLES,
    DEFAULT_SEED,
    estimate,
    query_ndcg,
)
from odyssean.evals.run import run_arm

NDCG_METRIC = "ndcg_at_10"
UNDEFINED_METRIC = "queries_without_relevant"
UNAVAILABLE_PREFIX = "model unavailable: "

ManifestFactory = Callable[[dict[str, str], dict[str, str]], RunManifest]


def measure_arm(arm: RetrievalArm, pairs: PairSet, *, seed: int, resamples: int) -> ArmOutcome:
    """nDCG@10 per query, its mean and bootstrap interval; queries without a relevant item are
    excluded (nDCG is undefined there) and counted."""
    per_query: dict[str, float] = {}
    undefined = 0
    for query in pairs.queries:
        value = query_ndcg(query, arm.rank(query).ranked)
        if value is None:
            undefined += 1
        else:
            per_query[query.query_id] = value
    metrics = [MetricValue(name=UNDEFINED_METRIC, value=float(undefined), n=len(pairs.queries))]
    if per_query:
        est = estimate(list(per_query.values()), seed=seed, resamples=resamples)
        metrics.insert(
            0,
            MetricValue(
                name=NDCG_METRIC, value=est.value, ci_low=est.low, ci_high=est.high, n=est.n
            ),
        )
    return ArmOutcome(status="ok", metrics=metrics, per_query=per_query)


def run_retrieval_arm(
    name: str,
    pairs: PairSet,
    backends: Backends,
    make_manifest: ManifestFactory,
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> ArmRecord:
    try:
        arm = build_arm(name, backends)
    except ModelUnavailableError as exc:
        skipped = ArmOutcome(status="skipped", reason=f"{UNAVAILABLE_PREFIX}{exc}", metrics=[])
        return run_arm(make_manifest({}, {}), lambda: skipped)
    manifest = make_manifest(arm.models(), arm.prompt_hashes())
    return run_arm(manifest, lambda: measure_arm(arm, pairs, seed=seed, resamples=resamples))
