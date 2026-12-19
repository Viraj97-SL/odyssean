"""The EXP-020 results table and decision rule, negative results included (FR-17, FR-21).

Rule (pre-registered in EXP-020): an LLM-using arm is proposed as the default only when the
paired bootstrap 95% interval of its primary-metric difference to `rules` (mean of role-family
and seniority correctness per posting) lies entirely above zero, no field's accuracy difference
lies entirely below zero, and its cost per 1,000 postings is at most `MAX_COST_USD_PER_1000`.
Meeting the rule only proposes the arm: the default changes through an ADR and the maintainer's
approval, so `default_unchanged` is always true here. Every arm has a row, run or not.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.evals.experiments.enrich_arms import (
    ENRICH_ARM_NAMES,
    ENRICH_LLM_ARMS,
    EXPERIMENT_ARMS,
)
from odyssean.evals.experiments.enrich_runner import (
    COST_PER_1000,
    FALLBACKS,
    FIELDS,
    metric_name,
    routed_share_name,
)
from odyssean.evals.records import ArmRecord
from odyssean.evals.retrieval_stats import (
    DEFAULT_RESAMPLES,
    DEFAULT_SEED,
    Estimate,
    paired_difference,
)

BASELINE_ARM: Final = "rules"
MAX_COST_USD_PER_1000: Final = 1.0
PRIMARY_FIELDS: Final = ("role_family", "seniority")
NOT_RUN: Final = "not run"


@dataclass(frozen=True)
class EnrichRow:
    arm: str
    status: str  # ok | skipped | not run
    reason: str | None
    metrics: dict[str, Estimate]
    primary_vs_rules: Estimate | None
    field_vs_rules: dict[str, Estimate]
    fallbacks: float | None = None


@dataclass(frozen=True)
class EnrichReport:
    experiment: str
    rows: tuple[EnrichRow, ...]
    resamples: int
    seed: int


@dataclass(frozen=True)
class ArmVerdict:
    arm: str
    meets_rule: bool
    reason: str


@dataclass(frozen=True)
class EnrichDecision:
    verdicts: tuple[ArmVerdict, ...]
    meeting_rule: tuple[str, ...]
    proposed: str | None
    default: str = BASELINE_ARM
    default_unchanged: bool = True


def _estimates(record: ArmRecord) -> dict[str, Estimate]:
    found: dict[str, Estimate] = {}
    for m in record.outcome.metrics:
        if m.value is not None:
            low = m.value if m.ci_low is None else m.ci_low
            high = m.value if m.ci_high is None else m.ci_high
            found[m.name] = Estimate(m.value, low, high, m.n)
    return found


def _primary(record: ArmRecord) -> dict[str, float]:
    """Per posting: mean of role-family and seniority correctness, where both are labelled."""
    per = record.outcome.per_query
    ids = {k.split("/", 1)[1] for k in per if k.startswith(f"{PRIMARY_FIELDS[0]}/")}
    ids &= {k.split("/", 1)[1] for k in per if k.startswith(f"{PRIMARY_FIELDS[1]}/")}
    return {i: sum(per[f"{f}/{i}"] for f in PRIMARY_FIELDS) / len(PRIMARY_FIELDS) for i in ids}


def _paired(
    arm: dict[str, float], base: dict[str, float], seed: int, resamples: int
) -> Estimate | None:
    common = sorted(arm.keys() & base.keys())
    if not common:
        return None
    return paired_difference(
        [arm[i] for i in common], [base[i] for i in common], seed=seed, resamples=resamples
    )


def _field(record: ArmRecord, field: str) -> dict[str, float]:
    prefix = f"{field}/"
    return {
        k[len(prefix) :]: v for k, v in record.outcome.per_query.items() if k.startswith(prefix)
    }


def _row(
    name: str, record: ArmRecord | None, base: ArmRecord | None, seed: int, resamples: int
) -> EnrichRow:
    if record is None:
        return EnrichRow(name, NOT_RUN, "no record for this arm", {}, None, {})
    metrics = _estimates(record)
    fallbacks = metrics[FALLBACKS].value if FALLBACKS in metrics else None
    comparable = (
        record.outcome.status == "ok"
        and base is not None
        and base.outcome.status == "ok"
        and name != BASELINE_ARM
    )
    if not comparable or base is None:
        return EnrichRow(
            name, record.outcome.status, record.outcome.reason, metrics, None, {}, fallbacks
        )
    fields = {
        f: diff
        for f in FIELDS
        if (diff := _paired(_field(record, f), _field(base, f), seed, resamples)) is not None
    }
    primary = _paired(_primary(record), _primary(base), seed, resamples)
    return EnrichRow(
        name, record.outcome.status, record.outcome.reason, metrics, primary, fields, fallbacks
    )


def build_enrich_report(
    experiment: str,
    records: Sequence[ArmRecord],
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> EnrichReport:
    arms = EXPERIMENT_ARMS.get(experiment, ENRICH_ARM_NAMES)
    by_arm = {r.manifest.arm: r for r in records}
    base = by_arm.get(BASELINE_ARM)
    rows = tuple(_row(n, by_arm.get(n), base, seed, resamples) for n in arms)
    return EnrichReport(experiment, rows, resamples, seed)


def _interval(est: Estimate) -> str:
    return f"[{est.low:+.4f}, {est.high:+.4f}]"


def _verdict(row: EnrichRow) -> ArmVerdict:
    if row.status == NOT_RUN:
        return ArmVerdict(row.arm, False, "not run: no record for this arm")
    if row.status == "skipped" or row.primary_vs_rules is None:
        return ArmVerdict(row.arm, False, row.reason or "no paired comparison available")
    diff = row.primary_vs_rules
    cost = row.metrics.get(COST_PER_1000)
    worse = [f for f, d in row.field_vs_rules.items() if d.high < 0]
    problems: list[str] = []
    if diff.low <= 0:
        side = "below zero" if diff.high < 0 else "includes zero"
        problems.append(f"interval {_interval(diff)} {side}")
    if worse:
        problems.append(f"accuracy interval below zero for {', '.join(worse)}")
    if cost is None or cost.value > MAX_COST_USD_PER_1000:
        shown = "unknown" if cost is None else f"{cost.value:.4f}"
        problems.append(f"cost {shown} USD per 1,000 postings is above {MAX_COST_USD_PER_1000}")
    head = f"difference to rules {diff.value:+.4f}"
    if problems:
        return ArmVerdict(row.arm, False, f"does not meet the rule: {head}; " + "; ".join(problems))
    return ArmVerdict(row.arm, True, f"meets the rule: {head}, interval {_interval(diff)}")


def evaluate_enrich_rule(report: EnrichReport) -> EnrichDecision:
    """A verdict for every LLM-using arm; the cheapest one meeting the rule is only proposed."""
    rows = [r for r in report.rows if r.arm in ENRICH_LLM_ARMS]
    verdicts = tuple(_verdict(r) for r in rows)
    meeting = tuple(v.arm for v in verdicts if v.meets_rule)
    costs = {r.arm: r.metrics[COST_PER_1000].value for r in rows if COST_PER_1000 in r.metrics}
    proposed = min(meeting, key=lambda a: costs[a]) if meeting else None
    return EnrichDecision(verdicts, meeting, proposed)


def _cell(est: Estimate | None, digits: int = 3) -> str:
    return (
        "-"
        if est is None
        else f"{est.value:.{digits}f} [{est.low:.{digits}f}, {est.high:.{digits}f}]"
    )


def _diff(est: Estimate | None) -> str:
    return "-" if est is None else f"{est.value:+.3f} [{est.low:+.3f}, {est.high:+.3f}]"


def _field_line(row: EnrichRow, field: str) -> str:
    cells = [row.arm, field]
    for subset in ("all", "routed", "unrouted"):
        for measure in ("accuracy", "macro_f1"):
            cells.append(_cell(row.metrics.get(metric_name(field, subset, measure))))
    cells.append(_cell(row.metrics.get(routed_share_name(field))))
    cells.append(_diff(row.field_vs_rules.get(field)))
    return "| " + " | ".join(cells) + " |"


def _arm_line(row: EnrichRow) -> str:
    status = row.status if row.reason is None else f"{row.status} ({row.reason})"
    cost = row.metrics.get(COST_PER_1000)
    fallbacks = "-" if row.fallbacks is None else f"{row.fallbacks:.0f}"
    cells = [row.arm, status, _diff(row.primary_vs_rules), fallbacks, _cell(cost, 4)]
    return "| " + " | ".join(cells) + " |"


def render_enrich_markdown(report: EnrichReport, decision: EnrichDecision) -> str:
    """Every arm in both tables (skipped and not-run arms included) and the verdict lines."""
    arms = [
        "| arm | status | primary vs rules [95% CI] | schema fallbacks | USD per 1,000 postings |",
        "|---|---|---|---|---|",
        *(_arm_line(r) for r in report.rows),
    ]
    fields = [
        "| arm | field | acc all | F1 all | acc routed | F1 routed | acc unrouted | "
        "F1 unrouted | routed share | acc vs rules |",
        "|---|---|---|---|---|---|---|---|---|---|",
        *(_field_line(r, f) for r in report.rows for f in FIELDS),
    ]
    notes = [f"- {v.arm}: {v.reason}" for v in decision.verdicts]
    if decision.proposed:
        notes.append(
            f"Arms meeting the rule: {', '.join(decision.meeting_rule)}; proposed: "
            f"{decision.proposed}. A proposal only: the default stays {decision.default} until an "
            "ADR and the maintainer approve (default unchanged)."
        )
    else:
        notes.append(
            f"No LLM-using arm meets the rule: the {decision.default} stay the default "
            "(negative result recorded, default unchanged)."
        )
    context = (
        f"{report.experiment}: {report.resamples} bootstrap resamples, seed {report.seed}. "
        "Routed = the rules say other / unknown / unparsed amount (same postings for every arm)."
    )
    return "\n".join([context, "", *arms, "", *fields, "", *notes])
