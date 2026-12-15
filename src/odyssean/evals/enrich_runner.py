"""Run one EXP-020 arm over a posting set and return its record (FR-17).

Metrics per field (role family, seniority, salary where labelled): accuracy and macro-F1 on all
labelled postings, on the routed subset and on the unrouted subset, plus the routed share. The
routed subset is decided by the rules alone (the router's view), so it is the same postings for
every arm. Per-posting correctness goes to `per_query` under `<field>/<item id>` for paired
differences. Cost and calls are per 1,000 postings with bootstrap intervals over postings.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.enrich.hybrid import route
from odyssean.enrich.llm_enrich import Completer, RuleValues
from odyssean.evals.enrich_set import EnrichItem, EnrichSet
from odyssean.evals.experiments.enrich_arms import (
    ArmUnavailableError,
    EnrichArm,
    ItemResult,
    build_enrich_arm,
    rules_for,
)
from odyssean.evals.experiments.run import run_arm
from odyssean.evals.labels import SalaryLabel
from odyssean.evals.manifest import RunManifest
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue
from odyssean.evals.retrieval_stats import DEFAULT_RESAMPLES, DEFAULT_SEED, Estimate, estimate
from odyssean.metrics.functions import bootstrap_ci, macro_f1

FIELDS: Final = ("role_family", "seniority", "salary")
SUBSETS: Final = ("all", "routed", "unrouted")
COST_PER_1000: Final = "cost_usd_per_1000_postings"
CALLS_PER_1000: Final = "llm_calls_per_1000_postings"
FALLBACKS: Final = "schema_fallbacks"
PER_1000: Final = 1000.0
STATED: Final = "stated"
NOT_STATED: Final = "not_stated"
UNAVAILABLE_PREFIX: Final = "arm unavailable: "

ManifestFactory = Callable[[dict[str, str], dict[str, str]], RunManifest]


@dataclass(frozen=True)
class _Row:
    item_id: str
    truth: str
    predicted: str
    correct: float
    routed: bool


def metric_name(field: str, subset: str, measure: str) -> str:
    return f"{field}.{subset}.{measure}"


def routed_share_name(field: str) -> str:
    return f"{field}.routed_share"


def salary_correct(label: SalaryLabel, found: ItemResult) -> bool:
    """Minimum, maximum, currency and period all equal; "not stated" means no salary found."""
    salary = found.salary
    if not label.stated:
        return salary.minimum is None and salary.maximum is None
    period = None if salary.period is None else salary.period.value
    return (
        salary.minimum == label.min
        and salary.maximum == label.max
        and salary.currency == label.currency
        and period == label.period
    )


def _salary_class(minimum: object, maximum: object) -> str:
    return NOT_STATED if minimum is None and maximum is None else STATED


def _rows(
    items: Sequence[EnrichItem], results: Sequence[ItemResult], rules: Sequence[RuleValues]
) -> dict[str, list[_Row]]:
    rows: dict[str, list[_Row]] = {field: [] for field in FIELDS}
    for item, found, rule in zip(items, results, rules, strict=True):
        routing = route(rule, item.title, item.text)
        if item.role_family is not None:
            predicted = found.role_family.value
            rows["role_family"].append(
                _Row(
                    item.item_id,
                    item.role_family,
                    predicted,
                    float(predicted == item.role_family),
                    routing.role_family,
                )
            )
        if item.seniority is not None:
            predicted = found.seniority.value
            rows["seniority"].append(
                _Row(
                    item.item_id,
                    item.seniority,
                    predicted,
                    float(predicted == item.seniority),
                    routing.seniority,
                )
            )
        if item.salary is not None:
            truth = STATED if item.salary.stated else NOT_STATED
            predicted = _salary_class(found.salary.minimum, found.salary.maximum)
            rows["salary"].append(
                _Row(
                    item.item_id,
                    truth,
                    predicted,
                    float(salary_correct(item.salary, found)),
                    routing.salary,
                )
            )
    return rows


def _estimate_metric(name: str, est: Estimate, factor: float = 1.0) -> MetricValue:
    return MetricValue(
        name=name,
        value=est.value * factor,
        ci_low=est.low * factor,
        ci_high=est.high * factor,
        n=est.n,
    )


def _macro_f1_metric(name: str, rows: Sequence[_Row], seed: int, resamples: int) -> MetricValue:
    truth, predicted = [r.truth for r in rows], [r.predicted for r in rows]
    point = macro_f1(truth, predicted) or 0.0
    interval = bootstrap_ci(
        len(rows),
        lambda idx: macro_f1([truth[i] for i in idx], [predicted[i] for i in idx]),
        seed,
        resamples=resamples,
    )
    low, high = interval if interval else (point, point)
    return MetricValue(
        name=name, value=point, ci_low=min(low, point), ci_high=max(high, point), n=len(rows)
    )


def _field_metrics(
    field: str, rows: Sequence[_Row], seed: int, resamples: int
) -> list[MetricValue]:
    metrics: list[MetricValue] = []
    for subset in SUBSETS:
        chosen = [r for r in rows if subset == "all" or r.routed == (subset == "routed")]
        if not chosen:
            continue
        acc = estimate([r.correct for r in chosen], seed=seed, resamples=resamples)
        metrics.append(_estimate_metric(metric_name(field, subset, "accuracy"), acc))
        metrics.append(
            _macro_f1_metric(metric_name(field, subset, "macro_f1"), chosen, seed, resamples)
        )
    if rows:
        share = estimate([float(r.routed) for r in rows], seed=seed, resamples=resamples)
        metrics.append(_estimate_metric(routed_share_name(field), share))
    return metrics


def measure_enrich_arm(arm: EnrichArm, data: EnrichSet, *, seed: int, resamples: int) -> ArmOutcome:
    """Run every posting through the arm and score it against the human labels."""
    rules = [rules_for(item) for item in data.items]
    results = [arm.classify(item, rule) for item, rule in zip(data.items, rules, strict=True)]
    rows = _rows(data.items, results, rules)
    metrics: list[MetricValue] = []
    per_query: dict[str, float] = {}
    for field in FIELDS:
        metrics += _field_metrics(field, rows[field], seed, resamples)
        per_query |= {f"{field}/{r.item_id}": r.correct for r in rows[field]}
    usd = [r.cost_usd for r in results]
    calls = [float(r.calls) for r in results]
    metrics.append(
        _estimate_metric(COST_PER_1000, estimate(usd, seed=seed, resamples=resamples), PER_1000)
    )
    metrics.append(
        _estimate_metric(CALLS_PER_1000, estimate(calls, seed=seed, resamples=resamples), PER_1000)
    )
    metrics.append(MetricValue(name=FALLBACKS, value=float(arm.fallback_count), n=len(results)))
    return ArmOutcome(status="ok", metrics=metrics, per_query=per_query)


def run_enrich_arm(
    name: str,
    data: EnrichSet,
    client: Completer | None,
    make_manifest: ManifestFactory,
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> ArmRecord:
    """One arm's record; an arm without its LLM client is a skipped record with the reason."""
    try:
        arm = build_enrich_arm(name, client)
    except ArmUnavailableError as exc:
        skipped = ArmOutcome(status="skipped", reason=f"{UNAVAILABLE_PREFIX}{exc}", metrics=[])
        return run_arm(make_manifest({}, {}), lambda: skipped)
    manifest = make_manifest(arm.models(), arm.prompt_hashes())
    return run_arm(manifest, lambda: measure_enrich_arm(arm, data, seed=seed, resamples=resamples))
