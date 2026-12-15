"""The EXP-021 results table and rule, negative results included (FR-19, FR-21).

Rule (pre-registered in EXP-021, TEST_STRATEGY row 13): a judge is calibrated only if Cohen's
kappa on the collapsed grades is at least 0.6 as a point estimate. The lower bound against 0.6
and the position against the intra-rater ceiling are extra lines, not decisions. A judge that
misses the rule stays optional and uncalibrated; every arm has a row, run or not.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.evals.experiments.judge_arm import JUDGE_ARM_NAMES
from odyssean.evals.judge_calibration import GRADES
from odyssean.evals.judge_runner import (
    BIAS,
    INTRA_KAPPA,
    INTRA_PABAK,
    INVALID_SHARE,
    KAPPA,
    KAPPA_LINEAR,
    KAPPA_QUADRATIC,
    PABAK,
    PAIRS,
    QUERIES,
    confusion_name,
)
from odyssean.evals.records import ArmRecord
from odyssean.evals.retrieval_stats import DEFAULT_RESAMPLES, DEFAULT_SEED, Estimate

KAPPA_THRESHOLD: Final = 0.6
NOT_RUN: Final = "not run"


@dataclass(frozen=True)
class JudgeRow:
    arm: str
    status: str  # ok | skipped | not run
    reason: str | None
    metrics: dict[str, Estimate]


@dataclass(frozen=True)
class JudgeReport:
    experiment: str
    rows: tuple[JudgeRow, ...]
    resamples: int
    seed: int


@dataclass(frozen=True)
class JudgeVerdict:
    arm: str
    calibrated: bool
    reason: str


@dataclass(frozen=True)
class JudgeDecision:
    verdicts: tuple[JudgeVerdict, ...]
    calibrated: tuple[str, ...]
    default_unchanged: bool = True


def _estimates(record: ArmRecord) -> dict[str, Estimate]:
    found: dict[str, Estimate] = {}
    for m in record.outcome.metrics:
        if m.value is not None:
            low = m.value if m.ci_low is None else m.ci_low
            high = m.value if m.ci_high is None else m.ci_high
            found[m.name] = Estimate(m.value, low, high, m.n)
    return found


def build_judge_report(
    experiment: str,
    records: Sequence[ArmRecord],
    *,
    seed: int = DEFAULT_SEED,
    resamples: int = DEFAULT_RESAMPLES,
) -> JudgeReport:
    by_arm = {r.manifest.arm: r for r in records}
    rows: list[JudgeRow] = []
    for name in JUDGE_ARM_NAMES:
        record = by_arm.get(name)
        if record is None:
            rows.append(JudgeRow(name, NOT_RUN, "no record for this arm", {}))
        else:
            rows.append(
                JudgeRow(name, record.outcome.status, record.outcome.reason, _estimates(record))
            )
    return JudgeReport(experiment, tuple(rows), resamples, seed)


def _verdict(row: JudgeRow) -> JudgeVerdict:
    if row.status == NOT_RUN:
        return JudgeVerdict(row.arm, False, "not run: no record for this arm")
    kappa = row.metrics.get(KAPPA)
    if row.status == "skipped" or kappa is None:
        return JudgeVerdict(row.arm, False, row.reason or "no kappa available")
    detail = f"kappa {kappa.value:.3f} [{kappa.low:.3f}, {kappa.high:.3f}]"
    if kappa.value < KAPPA_THRESHOLD:
        return JudgeVerdict(
            row.arm, False, f"does not meet the rule: {detail} is below {KAPPA_THRESHOLD}"
        )
    bound = "lower bound also" if kappa.low >= KAPPA_THRESHOLD else "lower bound below"
    return JudgeVerdict(
        row.arm, True, f"meets the rule: {detail}; {bound} {KAPPA_THRESHOLD} (extra line)"
    )


def evaluate_judge_rule(report: JudgeReport) -> JudgeDecision:
    verdicts = tuple(_verdict(r) for r in report.rows)
    return JudgeDecision(verdicts, tuple(v.arm for v in verdicts if v.calibrated))


def _cell(est: Estimate | None, digits: int = 3, signed: bool = False) -> str:
    if est is None:
        return "-"
    sign = "+" if signed else ""
    fmt = f"{sign}.{digits}f"
    return f"{est.value:{fmt}} [{est.low:{fmt}}, {est.high:{fmt}}]"


def _row_line(row: JudgeRow) -> str:
    status = row.status if row.reason is None else f"{row.status} ({row.reason})"
    m = row.metrics
    count = m.get(PAIRS)
    queries = m.get(QUERIES)
    cells = [
        row.arm,
        status,
        _cell(m.get(KAPPA)),
        _cell(m.get(PABAK)),
        _cell(m.get(KAPPA_LINEAR)),
        _cell(m.get(KAPPA_QUADRATIC)),
        _cell(m.get(BIAS), signed=True),
        "-" if count is None else f"{count.value:.0f}",
        "-" if queries is None else f"{queries.value:.0f}",
        "-" if INVALID_SHARE not in m else f"{m[INVALID_SHARE].value:.3f}",
    ]
    return "| " + " | ".join(cells) + " |"


def _confusion_lines(row: JudgeRow) -> list[str]:
    if confusion_name(0, 0) not in row.metrics:
        return []
    header = "| " + row.arm + " human \\ judge | " + " | ".join(str(g) for g in GRADES) + " |"
    lines = [header, "|---|" + "---|" * len(GRADES)]
    for h in GRADES:
        counts = [f"{row.metrics[confusion_name(h, j)].value:.0f}" for j in GRADES]
        lines.append(f"| {h} | " + " | ".join(counts) + " |")
    return lines


def _ceiling(report: JudgeReport) -> str:
    for row in report.rows:
        if INTRA_KAPPA in row.metrics:
            pabak = row.metrics.get(INTRA_PABAK)
            extra = "" if pabak is None else f", PABAK {pabak.value:.3f}"
            return (
                f"Intra-rater ceiling (uncollapsed grade, so not like for like): kappa "
                f"{row.metrics[INTRA_KAPPA].value:.3f}{extra}."
            )
    return "Intra-rater ceiling: not available in the frozen manifest."


def render_judge_markdown(report: JudgeReport, decision: JudgeDecision) -> str:
    """Every arm in the table (skipped and not-run arms included), matrices and verdicts."""
    head = [
        "| arm | status | kappa (collapsed) [95% CI] | PABAK | linear weighted kappa | "
        "quadratic weighted kappa | mean bias | graded pairs | queries | invalid share |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    matrices = [line for row in report.rows for line in _confusion_lines(row)]
    notes = [f"- {v.arm}: {v.reason}" for v in decision.verdicts]
    if decision.calibrated:
        notes.append(f"Calibrated under the rule: {', '.join(decision.calibrated)}.")
    else:
        notes.append(
            "No judge meets the rule: it stays optional and uncalibrated (negative result "
            "recorded, default unchanged)."
        )
    context = (
        f"{report.experiment}: {report.resamples} bootstrap resamples, seed {report.seed}; "
        f"rule: kappa on collapsed grades at least {KAPPA_THRESHOLD}."
    )
    return "\n".join(
        [context, "", *head, *(_row_line(r) for r in report.rows), "", *matrices, "",
         _ceiling(report), *notes]
    )  # fmt: skip
