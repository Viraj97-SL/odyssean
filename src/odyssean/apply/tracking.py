"""Application tracking (FR-23, FR-24; AC-23, AC-24): status history, notes, outcomes, funnel, CSV.

Everything here is a plain service function over the apply store; the CLI (A55) and UI (A56) wrap
them. Outcomes (`no_response`, `rejected`, `interview`, `offer`, `withdrawn`) are written only by
`record_outcome`, which is only called from a user command: no state change, detector or sync
ever sets one, and a test scans the source tree to keep it that way. An outcome needs a submitted
application (`confirmed` or `user_attested`). `mark_submitted` is the user's attestation: it never
produces `confirmed`. The CSV export has fixed columns, so plan values and CV text never reach
it, and cells that a spreadsheet would read as a formula are defused.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine, select, update

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.confirm import attest_submission
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.store.tables import application_events, applications

OUTCOMES: Final = ("no_response", "rejected", "interview", "offer", "withdrawn")
SUBMITTED_STATES: Final = frozenset({State.CONFIRMED.value, State.USER_ATTESTED.value})
NO_OUTCOME: Final = "none"
CSV_COLUMNS: Final = (
    "application_id",
    "job_id",
    "employer",
    "source_channel",
    "ats",
    "state",
    "outcome",
    "notes",
    "created_at",
    "updated_at",
)
_FORMULA_PREFIXES: Final = ("=", "+", "-", "@", "\t", "\r")

Clock = Callable[[], datetime]


class OutcomeRefusedError(ValueError):
    """The outcome is unknown, or the application was never submitted."""


@dataclass(frozen=True)
class ApplicationRow:
    application_id: str
    job_id: str
    employer: str
    source_channel: str
    ats: str
    state: str
    outcome: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class StatusChange:
    from_state: str | None
    to_state: str
    at: datetime


@dataclass(frozen=True)
class Funnel:
    total: int
    by_status: dict[str, int]
    by_outcome: dict[str, int]
    by_source: dict[str, int]


def list_applications(engine: Engine, *, state: str | None = None) -> list[ApplicationRow]:
    query = select(applications).order_by(applications.c.created_at, applications.c.application_id)
    if state is not None:
        query = query.where(applications.c.state == state)
    with engine.connect() as conn:
        rows = conn.execute(query).mappings().all()
    return [
        ApplicationRow(**{k: row[k] for k in ApplicationRow.__dataclass_fields__}) for row in rows
    ]


def status_history(engine: Engine, application_id: str) -> list[StatusChange]:
    query = (
        select(
            application_events.c.from_state, application_events.c.to_state, application_events.c.at
        )
        .where(
            application_events.c.application_id == application_id,
            application_events.c.event_type == "transition",
        )
        .order_by(application_events.c.id)
    )
    with engine.connect() as conn:
        return [StatusChange(r.from_state, r.to_state, r.at) for r in conn.execute(query)]


def add_note(
    engine: Engine, application_id: str, text: str, *, clock: Clock = lambda: datetime.now(UTC)
) -> None:
    """Append a dated line to the application's notes."""
    line = f"[{clock().isoformat(timespec='seconds')}] {text.strip()}"
    with engine.begin() as conn:
        current = conn.execute(
            select(applications.c.notes).where(applications.c.application_id == application_id)
        ).scalar_one()
        joined = f"{current}\n{line}" if current else line
        conn.execute(
            update(applications)
            .where(applications.c.application_id == application_id)
            .values(notes=joined)
        )


def record_outcome(
    engine: Engine,
    audit: AuditLog,
    application_id: str,
    outcome: str,
    *,
    clock: Clock = lambda: datetime.now(UTC),
) -> None:
    """The only writer of `applications.outcome`; called from a user command (FR-24)."""
    if outcome not in OUTCOMES:
        raise OutcomeRefusedError(f"unknown outcome: {outcome[:30]!r}")
    with engine.begin() as conn:
        state = conn.execute(
            select(applications.c.state).where(applications.c.application_id == application_id)
        ).scalar_one()
        if state not in SUBMITTED_STATES:
            raise OutcomeRefusedError(f"no outcome for an application that is {state}")
        conn.execute(
            update(applications)
            .where(applications.c.application_id == application_id)
            .values(outcome=outcome, updated_at=clock())
        )
    audit.append(
        application_id, "user_event", meta={"event": "outcome_recorded", "outcome": outcome}
    )


def abandon(flow: ApplyFlow, application_id: str) -> State:
    """The user gives the application up (`apply abandon`)."""
    return flow.stop(application_id, State.ABANDONED, "user_abandoned")


def mark_submitted(flow: ApplyFlow, application_id: str) -> State:
    """The user says they submitted (`apply mark-submitted`): `user_attested`, never `confirmed`.

    From `filled_awaiting_user` the application first passes through `submit_unconfirmed`, since
    no confirmation page was observed.
    """
    if flow.state_of(application_id) is State.FILLED_AWAITING_USER:
        flow.conclude(application_id, State.SUBMIT_UNCONFIRMED, "no confirmation observed")
    return attest_submission(flow, application_id)


def funnel(engine: Engine) -> Funnel:
    rows = list_applications(engine)
    return Funnel(
        total=len(rows),
        by_status=dict(Counter(r.state for r in rows)),
        by_outcome=dict(Counter(r.outcome or NO_OUTCOME for r in rows)),
        by_source=dict(Counter(r.source_channel for r in rows)),
    )


def _safe_cell(value: object) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def export_csv(engine: Engine) -> str:
    """All applications as CSV with fixed columns: no plan values, answers or CV text."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in list_applications(engine):
        writer.writerow([_safe_cell(getattr(row, column)) for column in CSV_COLUMNS])
    return buffer.getvalue()
