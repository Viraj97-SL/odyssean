"""The EXP-022 metrics of one arm, from its trials, conformance results and footprint.

Names are stable: `pass_at_<k>` and `pass_pow_<k>` are means over scenarios, with the scenario's
own value under `pass_at_<k>.<scenario>`; `n` of a metric is the number it was computed over.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from odyssean.agents.conformance import CheckResult
from odyssean.agents.runtime import CapName
from odyssean.agents.scoring import ScoreReport, score_trials
from odyssean.evals.experiments.runtime_footprint import Footprint
from odyssean.evals.experiments.runtime_trials import TrialResult
from odyssean.evals.records import ArmOutcome, MetricValue

DECISION_K = 3


def _by_scenario(trials: Sequence[TrialResult]) -> dict[str, list[bool]]:
    grouped: dict[str, list[bool]] = defaultdict(list)
    for trial in trials:
        grouped[trial.scenario].append(trial.passed)
    return dict(grouped)


def scenario_reports(trials: Sequence[TrialResult]) -> dict[str, ScoreReport]:
    return {key: score_trials(outcomes) for key, outcomes in _by_scenario(trials).items()}


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _score_metrics(reports: dict[str, ScoreReport]) -> list[MetricValue]:
    count = len(reports)
    per_k: dict[tuple[str, int], dict[str, float]] = defaultdict(dict)
    for key, report in reports.items():
        for score in report.scores:
            per_k[("pass_at", score.k)][key] = score.pass_at_k
            per_k[("pass_pow", score.k)][key] = score.pass_pow_k
    metrics: list[MetricValue] = []
    for (kind, k), values in sorted(per_k.items()):
        metrics.append(MetricValue(name=f"{kind}_{k}", value=_mean(list(values.values())), n=count))
        metrics += [
            MetricValue(name=f"{kind}_{k}.{key}", value=value, n=reports[key].n)
            for key, value in sorted(values.items())
        ]
    return metrics


def _flag(value: bool) -> float:
    return 1.0 if value else 0.0


def build_outcome(
    trials: Sequence[TrialResult],
    conformance: Sequence[CheckResult],
    caps: dict[CapName, bool],
    footprint: Footprint,
) -> ArmOutcome:
    reports = scenario_reports(trials)
    passed = sum(1 for c in conformance if c.passed)
    cap_flags = [_flag(ok) for ok in caps.values()]
    metrics = [
        MetricValue(name="conformance_passed", value=float(passed), n=len(conformance)),
        MetricValue(name="scenarios", value=float(len(reports)), n=len(reports)),
        *_score_metrics(reports),
        MetricValue(
            name="trace_completeness",
            value=_mean([_flag(t.trace_complete) for t in trials]),
            n=len(trials),
        ),
        MetricValue(name="code_lines", value=float(footprint.code_lines), n=1),
        MetricValue(name="import_ms_median", value=footprint.import_ms, n=1),
        MetricValue(name="added_packages", value=float(footprint.added_packages), n=1),
        MetricValue(name="install_mib", value=footprint.install_mib, n=1),
        MetricValue(name="added_packages_not_installed", value=float(footprint.not_installed), n=1),
        MetricValue(name="cap_enforced", value=_mean(cap_flags), n=len(caps)),
        *(
            MetricValue(name=f"cap_enforced.{cap}", value=_flag(ok), n=1)
            for cap, ok in caps.items()
        ),
    ]
    per_scenario = {
        key: next(s.pass_pow_k for s in report.scores if s.k == DECISION_K)
        for key, report in reports.items()
        if any(s.k == DECISION_K for s in report.scores)
    }
    return ArmOutcome(status="ok", metrics=metrics, per_query=per_scenario)
