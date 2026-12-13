"""Plain-text output of the `apply` commands (NFR-7: readable by keyboard and screen reader)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from odyssean.apply.audit import AuditRecord
from odyssean.apply.tracking import ApplicationRow, Funnel

if TYPE_CHECKING:  # importing the service pulls in the browser layer (`apply` extra)
    from odyssean.services.apply import StatusReport

NO_APPLICATIONS = "no applications yet; run `odyssean apply plan JOB_ID`"


def render_status(report: StatusReport) -> str:
    row = report.application
    lines = [
        f"application id: {row.application_id}",
        f"job: {row.job_id}   employer: {row.employer}   ats: {row.ats}",
        f"state: {row.state}   outcome: {row.outcome or 'none'}",
    ]
    lines += [
        f"  {c.at:%Y-%m-%d %H:%M} {c.from_state or '-'} -> {c.to_state}" for c in report.history
    ]
    lines.append(f"next: {report.next_step}")
    return "\n".join(lines)


def render_list(rows: Sequence[ApplicationRow]) -> str:
    if not rows:
        return NO_APPLICATIONS
    return "\n".join(
        f"{r.application_id}  {r.state:<20} {r.outcome or '-':<12} {r.employer} ({r.ats})"
        for r in rows
    )


def render_funnel(summary: Funnel) -> str:
    lines = [f"total: {summary.total}"]
    for title, counts in (
        ("status", summary.by_status),
        ("outcome", summary.by_outcome),
        ("source", summary.by_source),
    ):
        lines.append(f"by {title}: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return "\n".join(lines)


def render_audit(records: Sequence[AuditRecord]) -> str:
    if not records:
        return "no audit records for this application"
    return "\n".join(f"{r.seq:>5}  {r.at:%Y-%m-%d %H:%M:%S}  {r.event_type}" for r in records)
