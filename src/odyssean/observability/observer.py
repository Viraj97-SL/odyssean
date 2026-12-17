"""The run observer: one place the runner reports to (SPEC-004, ADR-0011).

`Observability` holds the process-wide pieces built from settings: a tracer, an optional
healthcheck pinger and an optional alerter. `Observability.for_run` binds them to one run with
its event log and gives the runner a `RunObserver`. With nothing configured, only the event log
is active, and every piece is best-effort.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Engine

from odyssean.config.settings import Settings
from odyssean.observability import events
from odyssean.observability.alerts import FailureAlerter, Problem
from odyssean.observability.events import RunEventLog
from odyssean.observability.healthcheck import HealthcheckPinger
from odyssean.observability.tracing import NoopTracer, Tracer, make_tracer

logger = logging.getLogger("odyssean.observability")
OK_STATUS = "ok"


@dataclass(frozen=True)
class Observability:
    """Process-wide observability pieces; the default has none enabled."""

    tracer: Tracer = field(default_factory=NoopTracer)
    pinger: HealthcheckPinger | None = None
    alerter: FailureAlerter | None = None

    @classmethod
    def from_settings(cls, settings: Settings, environ: Mapping[str, str]) -> Observability:
        url = settings.healthcheck_url.get_secret_value() if settings.healthcheck_url else None
        return cls(
            tracer=make_tracer(environ),
            pinger=HealthcheckPinger.from_url(url),
            alerter=FailureAlerter(settings.email) if settings.alert_on_failure else None,
        )

    def for_run(self, engine: Engine, run_id: str, now: Callable[[], datetime]) -> RunObserver:
        return RunObserver(self, RunEventLog(engine, run_id, now), run_id)

    def notify_step_failed(self, run_id: str, step: str, error_type: str) -> None:
        """A step after the run (for example the snapshot build) failed: ping fail and alert."""
        self.ping_fail(run_id, f"{step} failed")
        self.alert(run_id, "failed", [Problem("step", step, "failed", error_type)])

    def close(self) -> None:
        self.tracer.shutdown()

    def ping_fail(self, run_id: str, status: str) -> None:
        if self.pinger is not None:
            self.pinger.fail(run_id, status)

    def alert(self, run_id: str, status: str, problems: Sequence[Problem]) -> None:
        if self.alerter is not None:
            self.alerter.alert(run_id, status, problems)


class RunObserver:
    """What the runner calls; owns the event log and spans of one run."""

    def __init__(self, parent: Observability, log: RunEventLog, run_id: str) -> None:
        self._parent = parent
        self._log = log
        self._run_id = run_id

    # -- spans -------------------------------------------------------------------------------
    def run_span(self) -> AbstractContextManager[Any]:
        return self._parent.tracer.span("odyssean.run", {"run_id": self._run_id})

    def source_span(self, source: str) -> AbstractContextManager[Any]:
        return self._parent.tracer.span(
            "odyssean.source", {"run_id": self._run_id, "source": source}
        )

    def stage_span(self, stage: str) -> AbstractContextManager[Any]:
        return self._parent.tracer.span("odyssean.stage", {"run_id": self._run_id, "stage": stage})

    # -- lifecycle ---------------------------------------------------------------------------
    def run_started(self, *, resumed: bool) -> None:
        self._log.emit(events.RUN_RESUMED if resumed else events.RUN_STARTED)
        if self._parent.pinger is not None:
            self._parent.pinger.start(self._run_id)

    def source_started(self, source: str) -> None:
        self._log.emit(events.SOURCE_STARTED, source=source)

    def source_finished(
        self, source: str, status: str, *, postings: int, pages: int, error_type: str | None
    ) -> None:
        self._log.emit(
            events.SOURCE_FINISHED,
            source=source,
            status=status,
            message=error_type,
            data={"postings": postings, "pages": pages},
        )

    def stage_started(self, stage: str) -> None:
        self._log.emit(events.STAGE_STARTED, stage=stage)

    def stage_finished(
        self, stage: str, status: str, counts: Mapping[str, int], error_type: str | None
    ) -> None:
        self._log.emit(
            events.STAGE_FINISHED, stage=stage, status=status, message=error_type, data=counts
        )

    def run_finished(self, status: str, problems: Sequence[Problem]) -> None:
        """The run ended (normally): record it, ping, and alert when it failed or degraded."""
        self._log.emit(events.RUN_FINISHED, status=status)
        self._after(status, problems)

    def run_crashed(self, error_type: str) -> None:
        """The run raised: record it, ping fail and alert."""
        self._log.emit(events.RUN_FAILED, status="failed", message=error_type)
        self._after("failed", [Problem("run", self._run_id, "failed", error_type)])

    def _after(self, status: str, problems: Sequence[Problem]) -> None:
        pinger = self._parent.pinger
        if pinger is not None:
            (pinger.success if status == OK_STATUS else pinger.fail)(self._run_id, status)
        if status != OK_STATUS:
            self._parent.alert(self._run_id, status, problems)
