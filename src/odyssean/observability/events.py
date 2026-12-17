"""The run timeline: `run_event` rows for the run, source and stage lifecycle (SPEC-004 FR-14).

Each event is its own short transaction, so it is visible to `odyssean runs show` at once. A
failure to write one is logged and swallowed: losing a timeline entry must not lose a run.
Messages are redacted and short; `data` holds counters, never posting text.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Engine, insert
from sqlalchemy.exc import SQLAlchemyError

from odyssean.config.logging import redact_text
from odyssean.storage.tables import run_event

logger = logging.getLogger("odyssean.observability")

RUN_STARTED: Final = "run_started"
RUN_RESUMED: Final = "run_resumed"
RUN_FINISHED: Final = "run_finished"
RUN_FAILED: Final = "run_failed"
SOURCE_STARTED: Final = "source_started"
SOURCE_FINISHED: Final = "source_finished"
STAGE_STARTED: Final = "stage_started"
STAGE_FINISHED: Final = "stage_finished"
MAX_MESSAGE_CHARS: Final = 300


class RunEventLog:
    """Writes the events of one run."""

    def __init__(self, engine: Engine, run_id: str, now: Callable[[], datetime]) -> None:
        self._engine = engine
        self._run_id = run_id
        self._now = now

    def emit(
        self,
        kind: str,
        *,
        source: str | None = None,
        stage: str | None = None,
        status: str | None = None,
        message: str | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        row = {
            "run_id": self._run_id,
            "at": self._now(),
            "kind": kind,
            "source": source,
            "stage": stage,
            "status": status,
            "message": redact_text(message)[:MAX_MESSAGE_CHARS] if message else None,
            "data": dict(data) if data else None,
        }
        try:
            with self._engine.begin() as conn:
                conn.execute(insert(run_event).values(**row))
        except SQLAlchemyError as exc:
            logger.warning(
                "could not record a run event",
                extra={"event_kind": kind, "error_type": type(exc).__name__},
            )
