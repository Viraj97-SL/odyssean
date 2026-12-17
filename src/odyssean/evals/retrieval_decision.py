"""The EXP-019 decision rule and the results table, negative results included (FR-21).

Rule (SPEC-005 Decision 3, pre-registered in EXP-019): an arm meets the rule when the paired
bootstrap 95% interval of its nDCG@10 difference to BM25 lies entirely above zero. Meeting it
only proposes the arm: the default does not change without ADR-0012 and the maintainer's
approval (FR-22), so `default_unchanged` is always true here. The comparison with the best
deterministic arm is reported for every arm as an extra line and does not gate the rule.
"""

from __future__ import annotations

from dataclasses import dataclass

from odyssean.evals.experiments.retrieval_arms import LLM_ARMS
from odyssean.evals.retrieval_report import BASELINE_ARM, ArmRow, RetrievalReport
from odyssean.evals.retrieval_stats import Estimate

NOT_RUN = "not run"


@dataclass(frozen=True)
class ArmVerdict:
    arm: str
    meets_rule: bool
    reason: str
    beats_best_deterministic: bool | None  # None: not comparable (skipped, or it is the best)


@dataclass(frozen=True)
class Decision:
    verdicts: tuple[ArmVerdict, ...]
    meeting_rule: tuple[str, ...]
    default_unchanged: bool


def _interval(est: Estimate) -> str:
    return f"[{est.low:+.4f}, {est.high:+.4f}]"


def _verdict(row: ArmRow) -> ArmVerdict:
    if row.status == NOT_RUN:
        return ArmVerdict(row.arm, False, "not run: no record for this arm", None)
    if row.status == "skipped" or row.vs_bm25 is None:
        return ArmVerdict(row.arm, False, row.reason or "no paired comparison available", None)
    beats_best = None if row.vs_best_deterministic is None else row.vs_best_deterministic.low > 0
    diff = row.vs_bm25
    if diff.low > 0:
        reason = f"meets the rule: difference to BM25 {diff.value:+.4f}, interval {_interval(diff)}"
        return ArmVerdict(row.arm, True, reason, beats_best)
    side = "below zero" if diff.high < 0 else "includes zero"
    reason = (
        f"does not meet the rule: difference to BM25 {diff.value:+.4f}, "
        f"interval {_interval(diff)} is {side}"
    )
    if diff.high < 0:
        reason = reason.replace("is below zero", "lies below zero (worse than BM25)")
    return ArmVerdict(row.arm, False, reason, beats_best)


def evaluate_rule(report: RetrievalReport) -> Decision:
    """A verdict for every arm except the BM25 baseline; none of them changes the default."""
    verdicts = tuple(_verdict(row) for row in report.rows if row.arm != BASELINE_ARM)
    meeting = tuple(v.arm for v in verdicts if v.meets_rule)
    return Decision(verdicts, meeting, default_unchanged=True)


def _cell(est: Estimate | None, digits: int = 4) -> str:
    if est is None:
        return "-"
    return f"{est.value:.{digits}f} [{est.low:.{digits}f}, {est.high:.{digits}f}]"


def _diff_cell(est: Estimate | None) -> str:
    return "-" if est is None else f"{est.value:+.4f} [{est.low:+.4f}, {est.high:+.4f}]"


def _row_line(row: ArmRow) -> str:
    status = row.status if row.reason is None else f"{row.status} ({row.reason})"
    cells = [
        row.arm,
        status,
        _cell(row.ndcg),
        _diff_cell(row.vs_bm25),
        _diff_cell(row.vs_best_deterministic),
        _cell(row.latency_p50_ms, 2),
        _cell(row.latency_p95_ms, 2),
        _cell(row.cost_per_1000, 4),
    ]
    return "| " + " | ".join(cells) + " |"


def _notes(report: RetrievalReport, decision: Decision) -> list[str]:
    lines: list[str] = []
    for v in decision.verdicts:
        lines.append(f"- {v.arm}: {v.reason}")
        if v.arm in LLM_ARMS and v.beats_best_deterministic is False:
            lines.append(
                f"  - {v.arm} does not beat the best deterministic arm "
                f"({report.best_deterministic}); the rule-based arm stays the default."
            )
    if decision.meeting_rule:
        lines.append(
            "Arms meeting the rule: "
            + ", ".join(decision.meeting_rule)
            + ". They are proposals only: the default changes through ADR-0012 and the "
            "maintainer's approval, so the default is unchanged until then."
        )
    else:
        lines.append("No arm meets the rule: default unchanged (the rule-based pipeline stays).")
    return lines


def render_markdown(report: RetrievalReport, decision: Decision) -> str:
    """The table of every arm (skipped and not-run arms included) and the verdict lines."""
    head = [
        "| arm | status | nDCG@10 [95% CI] | vs BM25 [95% CI] | vs best deterministic | "
        "p50 ms | p95 ms | LLM USD per 1,000 queries |",
        "|---|---|---|---|---|---|---|---|",
    ]
    context = [
        f"{report.experiment}: {report.resamples} bootstrap resamples, seed {report.seed}, "
        f"best deterministic arm: {report.best_deterministic or 'none'}, "
        f"hardware: {report.hardware_class or 'n/a'}.",
        "",
    ]
    return "\n".join(
        [*context, *head, *(_row_line(r) for r in report.rows), "", *_notes(report, decision)]
    )
