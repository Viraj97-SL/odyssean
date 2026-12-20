"""EXP-023 metrics for Agent A (discovery) against the rule baseline, per candidate company.

The unit of analysis is the candidate. An arm's value for a candidate is the share of its runs
that got a board accepted for a name that normalises to the candidate's name (the baseline has
one deterministic run, the agent several trials). Paired differences are agent minus baseline per
candidate, with a percentile bootstrap over candidates on the same resamples (EXP-023 decision
rule). Everything here is pure: runs in, `ArmOutcome` out.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.agents.board_recording import board_key
from odyssean.agents.discovery_baseline import AcceptedBoard
from odyssean.agents.discovery_verify import BoardCheck
from odyssean.evals.experiments.agents_runs import DiscoveryRun
from odyssean.evals.experiments.agents_scenarios import DiscoveryScenario, name_key
from odyssean.evals.records import ArmOutcome, MetricValue
from odyssean.evals.retrieval_stats import Estimate, estimate, paired_difference

BOOTSTRAP_SEED: Final = 20261219
RESAMPLES: Final = 10_000
PRECISION_MARGIN: Final = 0.05


@dataclass(frozen=True)
class CandidateKey:
    scenario_id: str
    kind: str
    name: str

    @property
    def query(self) -> str:
        return f"{self.scenario_id}/{self.name}"


def candidate_keys(scenarios: Sequence[DiscoveryScenario]) -> list[CandidateKey]:
    return [
        CandidateKey(s.scenario_id, s.kind, name_key(c.name))
        for s in scenarios
        for c in s.candidates
    ]


def _hits(run: DiscoveryRun) -> set[str]:
    return {name_key(b.name) for b in run.accepted}


def candidate_values(
    keys: Sequence[CandidateKey], runs: Sequence[DiscoveryRun]
) -> dict[str, float]:
    """Per candidate, the share of this arm's runs on its scenario that accepted it."""
    by_scenario: dict[str, list[set[str]]] = {}
    for run in runs:
        by_scenario.setdefault(run.scenario_id, []).append(_hits(run))
    values: dict[str, float] = {}
    for key in keys:
        trials = by_scenario.get(key.scenario_id, [])
        values[key.query] = sum(key.name in t for t in trials) / len(trials) if trials else 0.0
    return values


def make_metric(name: str, value: float | None, n: int, est: Estimate | None = None) -> MetricValue:
    return MetricValue(
        name=name,
        value=value,
        ci_low=est.low if est else None,
        ci_high=est.high if est else None,
        n=n,
    )


def _rate(name: str, keys: Sequence[CandidateKey], values: dict[str, float]) -> MetricValue:
    series = [values[k.query] for k in keys]
    if not series:
        return make_metric(name, None, 0)
    est = estimate(series, seed=BOOTSTRAP_SEED, resamples=RESAMPLES)
    return make_metric(name, est.value, est.n, est)


def _diff(
    name: str, keys: Sequence[CandidateKey], agent: dict[str, float], base: dict[str, float]
) -> MetricValue:
    if not keys:
        return make_metric(name, None, 0)
    est = paired_difference(
        [agent[k.query] for k in keys],
        [base[k.query] for k in keys],
        seed=BOOTSTRAP_SEED,
        resamples=RESAMPLES,
    )
    return make_metric(name, est.value, est.n, est)


def _is_correct(board: AcceptedBoard, scenario: DiscoveryScenario) -> bool:
    truth = scenario.truth.get(name_key(board.name))
    return truth is not None and truth == (board.ats_vendor.lower(), board.board_slug.lower())


def _precision(runs: Sequence[DiscoveryRun], scenarios: Sequence[DiscoveryScenario]) -> MetricValue:
    by_id = {s.scenario_id: s for s in scenarios if s.kind == "hide"}
    accepted = correct = 0
    for run in runs:
        scenario = by_id.get(run.scenario_id)
        if scenario is None:
            continue
        accepted += len(run.accepted)
        correct += sum(_is_correct(b, scenario) for b in run.accepted)
    return make_metric("precision_hidden", correct / accepted if accepted else None, accepted)


def _extras(runs: Sequence[DiscoveryRun], scenarios: Sequence[DiscoveryScenario]) -> float:
    names = {s.scenario_id: {name_key(c.name) for c in s.candidates} for s in scenarios}
    extra = sum(sum(name_key(b.name) not in names[r.scenario_id] for b in r.accepted) for r in runs)
    return extra / len(runs) if runs else 0.0


def _vendor_named(runs: Sequence[DiscoveryRun], boards: dict[str, BoardCheck]) -> MetricValue:
    total = vendor = 0
    for run in runs:
        for board in run.accepted:
            check = boards.get(board_key(board.ats_vendor, board.board_slug))
            total += 1
            vendor += bool(check and check.name_source == "vendor")
    return make_metric("vendor_named_share", vendor / total if total else None, total)


def _cost_metrics(runs: Sequence[DiscoveryRun]) -> list[MetricValue]:
    accepted = sum(len(r.accepted) for r in runs)
    fetches = sum(r.fetches for r in runs)
    spend = sum(r.cost_usd for r in runs)
    done = sum(r.outcome == "completed" for r in runs)
    return [
        make_metric("fetches_per_accepted", fetches / accepted if accepted else None, accepted),
        make_metric("usd_per_accepted", spend / accepted if accepted else None, accepted),
        make_metric("llm_calls_per_run", sum(r.llm_calls for r in runs) / len(runs), len(runs)),
        make_metric("completed_share", done / len(runs), len(runs)),
        make_metric("cost_usd_total", spend, len(runs)),
        make_metric("runs", float(len(runs)), len(runs)),
    ]


def _new_union(runs: Sequence[DiscoveryRun], scenarios: Sequence[DiscoveryScenario]) -> set[str]:
    new_ids = {s.scenario_id for s in scenarios if s.kind == "new"}
    return {
        board_key(b.ats_vendor, b.board_slug)
        for r in runs
        if r.scenario_id in new_ids
        for b in r.accepted
    }


def arm_outcome(
    runs: Sequence[DiscoveryRun],
    scenarios: Sequence[DiscoveryScenario],
    boards: dict[str, BoardCheck],
    base_values: dict[str, float] | None = None,
) -> ArmOutcome:
    """Metrics of one arm; with the baseline's per-candidate values, also paired differences."""
    keys = candidate_keys(scenarios)
    values = candidate_values(keys, runs)
    hidden = [k for k in keys if k.kind == "hide"]
    new = [k for k in keys if k.kind == "new"]
    metrics = [
        _rate("accept_rate_all", keys, values),
        _rate("accept_rate_hidden", hidden, values),
        _rate("accept_rate_new", new, values),
        _precision(runs, scenarios),
        make_metric("extra_accepted_per_run", _extras(runs, scenarios), len(runs)),
        _vendor_named(runs, boards),
        make_metric("new_boards_distinct", float(len(_new_union(runs, scenarios))), len(new)),
        *_cost_metrics(runs),
    ]
    if base_values is not None:
        metrics += [
            _diff("paired_diff_accept_all", keys, values, base_values),
            _diff("paired_diff_accept_hidden", hidden, values, base_values),
            _diff("paired_diff_accept_new", new, values, base_values),
        ]
    return ArmOutcome(status="ok", metrics=metrics, per_query=values)


def value_of(outcome: ArmOutcome, name: str) -> float | None:
    return next((m.value for m in outcome.metrics if m.name == name), None)


def low_of(outcome: ArmOutcome, name: str) -> float | None:
    return next((m.ci_low for m in outcome.metrics if m.name == name), None)


def high_of(outcome: ArmOutcome, name: str) -> float | None:
    return next((m.ci_high for m in outcome.metrics if m.name == name), None)


@dataclass(frozen=True)
class Verdict:
    beats_baseline: bool
    label: str
    conditions: dict[str, bool]


def discovery_verdict(agent: ArmOutcome, baseline: ArmOutcome) -> Verdict:
    """The EXP-023 rule for Agent A: coverage interval above zero, precision held, no loss."""
    low = low_of(agent, "paired_diff_accept_all")
    high = high_of(agent, "paired_diff_accept_all")
    precision_agent = value_of(agent, "precision_hidden") or 0.0
    precision_base = value_of(baseline, "precision_hidden") or 0.0
    new_diff = value_of(agent, "paired_diff_accept_new")
    conditions = {
        "coverage_interval_above_zero": low is not None and low > 0,
        "precision_within_margin": precision_agent >= precision_base - PRECISION_MARGIN,
        "no_loss_on_new": new_diff is not None and new_diff >= 0,
    }
    if all(conditions.values()):
        return Verdict(True, "agent better", conditions)
    if high is not None and high < 0:
        return Verdict(False, "baseline better", conditions)
    return Verdict(False, "inconclusive" if low is not None and low <= 0 else "not met", conditions)
