"""Stage status (FR-22): every stage says `ok`, `degraded`, `skipped` or `failed`, with a reason.

A missing extra or model degrades the run instead of stopping it. Failure reasons carry the
exception type only, never its message, because messages can contain CV text (T-37).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator


class StageStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    SKIPPED = "skipped"
    FAILED = "failed"


class StageReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    stage: str
    status: StageStatus
    reason: str | None = None

    @model_validator(mode="after")
    def _reason_unless_ok(self) -> Self:
        if self.status is not StageStatus.OK and not self.reason:
            raise ValueError("a stage that is not ok needs a reason")
        return self


class RunStatus(BaseModel):
    """Stage reports in first-seen order; a later report for a stage replaces the earlier."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stages: tuple[StageReport, ...] = ()

    def with_stage(self, report: StageReport) -> RunStatus:
        names = [s.stage for s in self.stages]
        if report.stage in names:
            stages = tuple(report if s.stage == report.stage else s for s in self.stages)
        else:
            stages = (*self.stages, report)
        return RunStatus(stages=stages)

    def stage(self, name: str) -> StageReport:
        for report in self.stages:
            if report.stage == name:
                return report
        raise KeyError(name)

    @property
    def result_status(self) -> StageStatus:
        """`degraded` when any stage degraded or failed; skipped stages do not count."""
        bad = {StageStatus.DEGRADED, StageStatus.FAILED}
        if any(s.status in bad for s in self.stages):
            return StageStatus.DEGRADED
        return StageStatus.OK

    @property
    def degraded_reasons(self) -> tuple[str, ...]:
        bad = {StageStatus.DEGRADED, StageStatus.FAILED}
        return tuple(s.reason for s in self.stages if s.status in bad and s.reason)


def ok(stage: str) -> StageReport:
    return StageReport(stage=stage, status=StageStatus.OK)


def skipped(stage: str, reason: str) -> StageReport:
    return StageReport(stage=stage, status=StageStatus.SKIPPED, reason=reason)


def unavailable(stage: str, component: str) -> StageReport:
    """The package or model for `component` is missing: the run continues, degraded."""
    return StageReport(stage=stage, status=StageStatus.DEGRADED, reason=f"{component} unavailable")


def failed(stage: str, error: BaseException) -> StageReport:
    return StageReport(
        stage=stage,
        status=StageStatus.FAILED,
        reason=f"{stage} failed ({type(error).__name__})",
    )


def zero_after_filters_message(excluded: dict[str, int]) -> str:
    """The empty candidate set is a result, not a failure (AC-22)."""
    if not excluded:
        return "no matches: no candidate jobs are available"
    ordered = sorted(excluded.items(), key=lambda item: (-item[1], item[0]))
    detail = ", ".join(f"{count} removed by {name}" for name, count in ordered)
    return f"no matches after filters ({detail})"
