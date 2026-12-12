"""The run report: machine-readable JSON plus a human summary (FR-33, NFR-4, NFR-8).

`build_report` turns a finished run into a `RunReport`, which the runner stores on the `run` row.
`render_summary` puts what needs attention (failed, degraded and skipped sources, policy
warnings) before what went fine. `exit_code` applies the configurable exit-code policy
(SPEC-001 question 8): by default only a failed run exits non-zero.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import Engine, select, update

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_OK
from odyssean.connectors.registry import SourceRegistry
from odyssean.delivery.models import SendResult
from odyssean.domain.policy import tos_review_age_days, tos_review_is_stale
from odyssean.llm.accounting import UsageReport
from odyssean.pipeline.stage import SourceResult, SourceStatus, StageResult
from odyssean.storage.tables import run

REPORT_VERSION: Final = 1
ATTENTION_ORDER: Final = ("failed", "degraded", "skipped", "ok")


class SourceReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_id: str
    status: str
    reason: str | None = None
    error_type: str | None = None
    postings: int = 0
    pages: int = 0
    complete: bool = True
    duration_seconds: float = 0.0


class StageReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    status: str
    counts: dict[str, int]
    duration_seconds: float = 0.0
    error_type: str | None = None


class RunReport(BaseModel):
    """What a run did. Contains no posting text, secrets or personal data."""

    model_config = ConfigDict(frozen=True)

    version: int = REPORT_VERSION
    run_id: str
    status: str
    started_at: AwareDatetime
    finished_at: AwareDatetime
    duration_seconds: float
    sources: list[SourceReport]
    stages: list[StageReport]
    totals: dict[str, int]
    llm: UsageReport | None = None
    policy_warnings: list[str]
    snapshot_send: SendResult | None = None  # set when the weekly snapshot email was handled


@dataclass(frozen=True)
class ExitPolicy:
    """When a finished run should exit non-zero. A failed run always does."""

    fail_on_degraded: bool = False
    fail_on_any_source_failure: bool = False


def _source_report(result: SourceResult) -> SourceReport:
    return SourceReport(
        source_id=result.source_id,
        status=result.status.value,
        reason=result.reason,
        error_type=result.error_type,
        postings=result.postings,
        pages=result.pages,
        complete=result.complete,
        duration_seconds=round(result.duration_seconds, 3),
    )


def _stage_report(result: StageResult) -> StageReport:
    return StageReport(
        name=result.name,
        status=result.status,
        counts=dict(result.counts),
        duration_seconds=round(result.duration_seconds, 3),
        error_type=result.error_type,
    )


def _policy_warnings(
    registry: SourceRegistry, sources: Sequence[SourceResult], today: date
) -> list[str]:
    attempted = [s for s in sources if s.status is not SourceStatus.SKIPPED]
    if not attempted:
        return ["no sources ran: none are enabled with credentials, or none were requested"]
    warnings: list[str] = []
    for result in attempted:
        policy = registry.policy(result.source_id)
        if tos_review_is_stale(policy, today=today):
            days = tos_review_age_days(policy, today=today)
            warnings.append(f"{result.source_id}: terms of use last reviewed {days} days ago")
    return warnings


def build_report(
    *,
    run_id: str,
    status: str,
    started_at: datetime,
    finished_at: datetime,
    sources: Sequence[SourceResult],
    stages: Sequence[StageResult],
    registry: SourceRegistry,
    llm: UsageReport | None,
) -> RunReport:
    """Assemble the report; policy warnings are judged as of the run's finish date."""
    return RunReport(
        run_id=run_id,
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        duration_seconds=(finished_at - started_at).total_seconds(),
        sources=[_source_report(s) for s in sources],
        stages=[_stage_report(s) for s in stages],
        totals={"fetched": sum(s.postings for s in sources)},
        llm=llm,
        policy_warnings=_policy_warnings(registry, sources, finished_at.date()),
    )


def exit_code(report: RunReport, policy: ExitPolicy) -> int:
    """0 unless the run failed, or the policy escalates degraded runs or any failed source."""
    if report.status == "failed":
        return EXIT_HARD_FAILURE
    if policy.fail_on_degraded and report.status == "degraded":
        return EXIT_HARD_FAILURE
    if policy.fail_on_any_source_failure and any(s.status == "failed" for s in report.sources):
        return EXIT_HARD_FAILURE
    return EXIT_OK


def _source_line(source: SourceReport) -> str:
    detail = f" - {source.reason}" if source.reason else ""
    return (
        f"  {source.source_id:<16} {source.status:<9} {source.postings:>5} postings "
        f"{source.duration_seconds:>7.1f}s{detail}"
    )


def render_summary(report: RunReport) -> str:
    """Human summary: sources that need attention come first, then the ones that went fine."""
    lines = [f"Run {report.run_id}: {report.status} in {report.duration_seconds:.1f}s"]
    ordered = sorted(report.sources, key=lambda s: (ATTENTION_ORDER.index(s.status), s.source_id))
    lines.append("Sources:")
    lines.extend(_source_line(s) for s in ordered)
    for stage in report.stages:
        counts = ", ".join(f"{k}={v}" for k, v in stage.counts.items())
        failed = f" ({stage.error_type})" if stage.status == "failed" else ""
        lines.append(f"Stage {stage.name}: {stage.status}{failed} {counts}".rstrip())
    if report.llm is not None:
        lines.append(f"LLM: {report.llm.llm_calls} calls, ${report.llm.cost_usd:.4f}")
    if report.snapshot_send is not None:
        sent = report.snapshot_send
        lines.append(
            f"Snapshot email: {sent.status} via {sent.transport} to {sent.recipient_count} "
            f"recipient(s) ({', '.join(sent.recipients_masked)})"
        )
    if report.policy_warnings:
        lines.append("Policy warnings:")
        lines.extend(f"  {w}" for w in report.policy_warnings)
    return "\n".join(lines)


def load_last_report(engine: Engine) -> RunReport | None:
    """The report of the most recent run that stored one (for `report last`)."""
    with engine.connect() as conn:
        stored: Any = conn.execute(
            select(run.c.report)
            .where(run.c.report.is_not(None))
            .order_by(run.c.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()
    if not isinstance(stored, dict) or "sources" not in stored:
        return None
    return RunReport.model_validate(stored)


def record_send_result(engine: Engine, result: SendResult, run_id: str | None = None) -> str | None:
    """Store `result` in a run report (the named run, else the latest); returns that run id."""
    with engine.begin() as conn:
        query = select(run.c.run_id, run.c.report).where(run.c.report.is_not(None))
        query = (
            query.where(run.c.run_id == run_id)
            if run_id
            else query.order_by(run.c.started_at.desc()).limit(1)
        )
        row = conn.execute(query).first()
        if row is None or not isinstance(row.report, dict):
            return None
        updated = {**row.report, "snapshot_send": result.model_dump(mode="json")}
        conn.execute(update(run).where(run.c.run_id == row.run_id).values(report=updated))
        return str(row.run_id)
