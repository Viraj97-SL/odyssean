"""EXP-023 metrics for Agent B (analyst) against the template commentary, per scenario.

The unit of analysis is the scenario (a synthetic week commented against the week before). An
agent's value for a scenario is the mean over its trials; the baseline is deterministic, so its
trials are identical and its single run stands for all of them. Yield is the share of runs that
deliver a draft (the checker passed). Informativeness is the number of figures the checker
verified in a delivered draft, zero when nothing is delivered. Pure: runs in, `ArmOutcome` out.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Final

from odyssean.agents.scoring import score_trials
from odyssean.evals.experiments.agents_discovery_metrics import (
    BOOTSTRAP_SEED,
    RESAMPLES,
    Verdict,
    high_of,
    low_of,
    make_metric,
    value_of,
)
from odyssean.evals.experiments.agents_runs import AnalystRun
from odyssean.evals.records import ArmOutcome, MetricValue
from odyssean.evals.retrieval_stats import estimate, paired_difference

YIELD_K: Final = 3
YIELD_FLOOR: Final = 0.80


def _group(runs: Sequence[AnalystRun]) -> dict[str, list[AnalystRun]]:
    grouped: dict[str, list[AnalystRun]] = defaultdict(list)
    for run in runs:
        grouped[run.scenario_id].append(run)
    return dict(grouped)


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def scenario_means(runs: Sequence[AnalystRun], field: str) -> dict[str, float]:
    """Per scenario, the mean over its runs of `field` (a bool counts as 0 or 1)."""
    return {
        sid: _mean([float(getattr(r, field)) for r in group]) for sid, group in _group(runs).items()
    }


def _pass_pow(runs: Sequence[AnalystRun], trials: int) -> dict[str, float]:
    """pass^k of yield per scenario; a deterministic arm repeats its one run `trials` times."""
    out: dict[str, float] = {}
    for sid, group in _group(runs).items():
        outcomes = [r.delivered for r in group]
        if len(outcomes) == 1:
            outcomes = outcomes * trials
        report = score_trials(outcomes)
        out[sid] = next(s.pass_pow_k for s in report.scores if s.k == min(YIELD_K, len(outcomes)))
    return out


def _mean_metric(name: str, per_scenario: dict[str, float]) -> list[MetricValue]:
    series = [per_scenario[k] for k in sorted(per_scenario)]
    est = estimate(series, seed=BOOTSTRAP_SEED, resamples=RESAMPLES)
    head = make_metric(name, est.value, est.n, est)
    return [head, *(make_metric(f"{name}.{k}", per_scenario[k], 1) for k in sorted(per_scenario))]


def _rates(runs: Sequence[AnalystRun]) -> list[MetricValue]:
    parsed = [r for r in runs if r.parsed]
    claims = sum(r.claims for r in parsed)
    delivered = sum(r.delivered for r in runs)
    spend = sum(r.cost_usd for r in runs)
    return [
        make_metric(
            "raw_faithfulness_rate",
            sum(r.delivered for r in parsed) / len(parsed) if parsed else None,
            len(parsed),
        ),
        make_metric(
            "unsupported_claim_rate",
            sum(r.claims_with_violations for r in parsed) / claims if claims else None,
            claims,
        ),
        make_metric("usd_per_issue", spend / delivered if delivered else None, delivered),
        make_metric("llm_calls_per_run", _mean([float(r.llm_calls) for r in runs]), len(runs)),
        make_metric("cost_usd_total", spend, len(runs)),
        make_metric("runs", float(len(runs)), len(runs)),
    ]


def arm_outcome(
    runs: Sequence[AnalystRun],
    trials: int,
    base_figures: dict[str, float] | None = None,
) -> ArmOutcome:
    """Metrics of one arm; given the baseline's figures per scenario, the paired difference."""
    figures = scenario_means(runs, "numbers_checked")
    metrics = [
        *_mean_metric("yield", scenario_means(runs, "delivered")),
        *_mean_metric("yield_pass_pow_3", _pass_pow(runs, trials)),
        *_mean_metric("figures_per_attempt", figures),
        *_mean_metric("claims_per_attempt", scenario_means(runs, "claims")),
        *_rates(runs),
    ]
    if base_figures is not None:
        ids = sorted(figures)
        est = paired_difference(
            [figures[i] for i in ids],
            [base_figures[i] for i in ids],
            seed=BOOTSTRAP_SEED,
            resamples=RESAMPLES,
        )
        metrics.append(make_metric("paired_diff_figures_per_attempt", est.value, est.n, est))
    return ArmOutcome(status="ok", metrics=metrics, per_query=scenario_means(runs, "delivered"))


def analyst_verdict(agent: ArmOutcome) -> Verdict:
    """The EXP-023 rule for Agent B: reliable yield first, then more verified figures."""
    pass_pow = value_of(agent, "yield_pass_pow_3")
    low = low_of(agent, "paired_diff_figures_per_attempt")
    high = high_of(agent, "paired_diff_figures_per_attempt")
    conditions = {
        "yield_pass_pow_3_at_least_floor": pass_pow is not None and pass_pow >= YIELD_FLOOR,
        "figures_interval_above_zero": low is not None and low > 0,
    }
    if all(conditions.values()):
        return Verdict(True, "agent better", conditions)
    if high is not None and high < 0:
        return Verdict(False, "baseline better", conditions)
    return Verdict(False, "inconclusive" if low is not None and low <= 0 else "not met", conditions)
