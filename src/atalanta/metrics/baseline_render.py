"""Markdown rendering of a baseline report (FR-34)."""

from __future__ import annotations

from collections import defaultdict

from atalanta.metrics.baseline_models import BaselineReport, MetricResult


def _number(value: float | None, unit: str) -> str:
    if value is None:
        return "n/a"
    if unit == "ratio":
        return f"{value:.3f}"
    return f"{value:g}"


def _interval(metric: MetricResult) -> str:
    return "" if metric.ci95 is None else f"[{metric.ci95[0]:.3f}, {metric.ci95[1]:.3f}]"


def _row(metric: MetricResult) -> str:
    if metric.status == "no_data":
        return f"| {metric.id} | {metric.name} | n/a | | | none | no data: {metric.reason} |"
    tag = metric.dataset_kind + (" (timing, varies)" if metric.volatile else "")
    snapshot = (metric.dataset or "")[:19]
    return (
        f"| {metric.id} | {metric.name} ({metric.unit}) | {_number(metric.value, metric.unit)} "
        f"| {_interval(metric)} | {metric.n} | {tag} | `{snapshot}` |"
    )


def _detail_lines(metrics: list[MetricResult]) -> list[str]:
    lines: list[str] = []
    for metric in metrics:
        if metric.status == "measured" and metric.detail:
            parts = ", ".join(f"{k}={v}" for k, v in sorted(metric.detail.items()))
            lines.append(f"- `{metric.id}` ({metric.dataset_kind}): {parts}")
    return lines


def render_markdown(report: BaselineReport) -> str:
    """The human-readable report: pinned inputs, metrics, agreement, sanity accuracy."""
    pinned = report.pinned
    out = [
        f"# {report.title}",
        "",
        *report.notes[:1],
        "",
        "## Pinned inputs",
        "",
        f"- Seed: {pinned.seed}",
        f"- Config hash: `{pinned.config_hash}`",
        f"- Command: `{pinned.command}`",
        f"- Code version: {pinned.code_version}; enrichment version: {pinned.enrichment_version}",
        "",
        "| Dataset | Kind | Items | Snapshot id |",
        "|---|---|---|---|",
        *(f"| {d.name} | {d.kind} | {d.items} | `{d.snapshot_id}` |" for d in pinned.datasets),
        "",
    ]
    by_stage: dict[int, list[MetricResult]] = defaultdict(list)
    for metric in report.metrics:
        by_stage[metric.stage].append(metric)
    out += ["## Metrics", "", "| Id | Metric | Value | 95% CI | n | Dataset | Snapshot |"]
    out += ["|---|---|---|---|---|---|---|"]
    for stage in sorted(by_stage):
        out += [_row(m) for m in by_stage[stage]]
    out += ["", "Details:", "", *_detail_lines(report.metrics), "", "## Labelling agreement", ""]
    if report.agreement:
        out += [
            "| Stage | Kappa | PABAK | Dropped | Labellers | Adjudicator |",
            "|---|---|---|---|---|---|",
        ]
        out += [
            f"| {a.stage} | {a.kappa} | {a.pabak} | {a.dropped_low_confidence} "
            f"| {', '.join(a.labellers)} | {a.adjudicator} |"
            for a in report.agreement
        ]
    else:
        out += ["No frozen silver set yet, so there is no labeller agreement to report."]
    out += ["", "## Labeller accuracy on the synthetic sanity subset", ""]
    if report.sanity_accuracy:
        out += [
            "| Task | Labeller | Correct | Items | Answered | Accuracy |",
            "|---|---|---|---|---|---|",
        ]
        out += [
            f"| {s.task} | {s.labeller} | {s.correct} | {s.items} | {s.answered} "
            f"| {s.accuracy:.3f} |"
            for s in report.sanity_accuracy
        ]
    else:
        out += ["Not run: no labeller answers were supplied (`--sanity-answers`)."]
    out += ["", "## Notes", "", *(f"- {n}" for n in report.notes[1:]), ""]
    return "\n".join(out)
