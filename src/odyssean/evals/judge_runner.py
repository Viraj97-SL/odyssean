"""Run one EXP-021 judge arm over the graded pairs and return its record (FR-19).

Metrics: Cohen's kappa and PABAK on the collapsed grades, linear and quadratic weighted kappa and
the mean bias on the four grades (each with a bootstrap interval), the confusion matrix as one
metric per cell, the share of invalid answers, cost per 1,000 pairs, and the maintainer's
intra-rater kappa and PABAK as the ceiling. A missing recording refuses the run.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from odyssean.evals.experiments.judge_arm import (
    JUDGE_ARM_NAMES,
    JudgedPair,
    judge_pairs,
    judge_prompt_hashes,
)
from odyssean.evals.experiments.retrieval_arms import CompletionClient
from odyssean.evals.experiments.run import run_arm
from odyssean.evals.human_set import IntraRater
from odyssean.evals.judge_calibration import GRADES, calibrate
from odyssean.evals.manifest import RunManifest
from odyssean.evals.pair_set import PairSet
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue
from odyssean.evals.retrieval_stats import DEFAULT_RESAMPLES, DEFAULT_SEED, Estimate, estimate

KAPPA: Final = "kappa"
PABAK: Final = "pabak"
KAPPA_LINEAR: Final = "kappa_linear"
KAPPA_QUADRATIC: Final = "kappa_quadratic"
BIAS: Final = "mean_bias"
INVALID_SHARE: Final = "invalid_share"
PAIRS: Final = "graded_pairs"
QUERIES: Final = "queries"
COST_PER_1000_PAIRS: Final = "cost_usd_per_1000_pairs"
INTRA_KAPPA: Final = "intra_rater_kappa"
INTRA_PABAK: Final = "intra_rater_pabak"
PER_1000: Final = 1000.0

ManifestFactory = Callable[[dict[str, str], dict[str, str]], RunManifest]


def confusion_name(human: int, judge: int) -> str:
    return f"confusion.human{human}.judge{judge}"


def _with_interval(name: str, est: Estimate, factor: float = 1.0) -> MetricValue:
    return MetricValue(
        name=name,
        value=est.value * factor,
        ci_low=est.low * factor,
        ci_high=est.high * factor,
        n=est.n,
    )


def _intra_metrics(intra: IntraRater | None) -> list[MetricValue]:
    if intra is None or intra.kappa is None:
        return []
    metrics = [MetricValue(name=INTRA_KAPPA, value=intra.kappa, n=intra.repeats)]
    if intra.pabak is not None:
        metrics.append(MetricValue(name=INTRA_PABAK, value=intra.pabak, n=intra.repeats))
    return metrics


def measure_judge(
    judged: list[JudgedPair], intra: IntraRater | None, *, seed: int, resamples: int
) -> ArmOutcome:
    """Agreement of the judge with the human grades over `judged`."""
    result = calibrate(
        [j.human for j in judged], [j.judge for j in judged], seed=seed, resamples=resamples
    )
    n = len(judged)
    metrics = [
        _with_interval(KAPPA, result.kappa),
        _with_interval(PABAK, result.pabak),
        _with_interval(KAPPA_LINEAR, result.kappa_linear),
        _with_interval(KAPPA_QUADRATIC, result.kappa_quadratic),
        _with_interval(BIAS, result.bias),
        MetricValue(name=INVALID_SHARE, value=sum(not j.valid for j in judged) / n, n=n),
        MetricValue(name=PAIRS, value=float(n), n=n),
        MetricValue(name=QUERIES, value=float(len({j.query_id for j in judged})), n=n),
        _with_interval(
            COST_PER_1000_PAIRS,
            estimate([j.cost_usd for j in judged], seed=seed, resamples=resamples),
            PER_1000,
        ),
    ]
    metrics += [
        MetricValue(name=confusion_name(h, j), value=float(result.confusion[h][j]), n=n)
        for h in GRADES
        for j in GRADES
    ]
    metrics += _intra_metrics(intra)
    per_pair = {f"{j.query_id}/{j.job_id}": float(j.judge) for j in judged}
    return ArmOutcome(status="ok", metrics=metrics, per_query=per_pair)


def run_judge_arm(
    name: str,
    pairs: PairSet,
    client: CompletionClient,
    intra: IntraRater | None,
    make_manifest: ManifestFactory,
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> ArmRecord:
    """One judge arm's record; a replay miss becomes a refusal (see `run_arm`)."""
    if name not in JUDGE_ARM_NAMES:
        raise KeyError(f"unknown arm {name!r}; known: {', '.join(JUDGE_ARM_NAMES)}")
    manifest = make_manifest({"judge": client.name}, judge_prompt_hashes())
    return run_arm(
        manifest,
        lambda: measure_judge(judge_pairs(pairs, client), intra, seed=seed, resamples=resamples),
    )
