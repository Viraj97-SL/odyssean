"""FR-23, FR-24 (AC-23, AC-24; A54): local tracking, funnel, CSV export and user-only outcomes."""

import csv
import io
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, insert, update

import odyssean
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import IllegalTransitionError, State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import application_events, applications
from odyssean.apply.tracking import (
    OUTCOMES,
    OutcomeRefusedError,
    abandon,
    add_note,
    export_csv,
    funnel,
    list_applications,
    mark_submitted,
    record_outcome,
    status_history,
)
from odyssean.config.settings import Settings

T0 = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
SENTINEL = "SYNTHETIC-CV-TEXT-SENTINEL"


class Rig:
    def __init__(self, root: Path) -> None:
        self.engine: Engine = open_apply_store(Settings(_env_file=None, data_dir=root / "data"))
        self.tick = 0
        self.audit = AuditLog(self.engine, clock=self.clock)
        self.flow = HandWrittenFlow(self.engine, self.audit, clock=self.clock)

    def clock(self) -> datetime:
        self.tick += 1
        return T0 + timedelta(minutes=self.tick)

    def add(self, app: str, source: str, state: State) -> None:
        self.flow.start(NewApplication(app, f"job-{app}", f"Employer {app}", source, "greenhouse"))
        self.force(app, state)

    def force(self, app: str, state: State) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(applications)
                .where(applications.c.application_id == app)
                .values(state=state.value)
            )


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def test_outcome_only_by_user_command(rig: Rig) -> None:
    """AC-24: an outcome is written by `record_outcome` alone, for a submitted application."""
    rig.add("a1", "direct", State.CONFIRMED)
    rig.add("a2", "direct", State.FILLED_AWAITING_USER)

    record_outcome(rig.engine, rig.audit, "a1", "interview", clock=rig.clock)

    rows = {r.application_id: r for r in list_applications(rig.engine)}
    assert rows["a1"].outcome == "interview"
    assert rows["a2"].outcome is None
    assert "user_event" in [r.event_type for r in rig.audit.records("a1")]
    with pytest.raises(OutcomeRefusedError):  # nothing was submitted, so there is no outcome
        record_outcome(rig.engine, rig.audit, "a2", "rejected", clock=rig.clock)
    with pytest.raises(OutcomeRefusedError):
        record_outcome(rig.engine, rig.audit, "a1", "hired-by-email", clock=rig.clock)
    assert set(OUTCOMES) == {"no_response", "rejected", "interview", "offer", "withdrawn"}


# SPEC-005 added `agent_run.outcome` in the separate eval store (a run status, not an application
# outcome). Modules in these packages may write that column, and the second assertion below proves
# they cannot reach the CV store's `applications` table, so the AC-24 guarantee is unchanged.
EVAL_STORE_ONLY_PACKAGES = ("agents",)
CV_STORE_REFERENCE = re.compile(r"cv_tables|\bapplications\b|odyssean\.apply")


def _is_eval_store_only(relative: Path) -> bool:
    return relative.parts[0] in EVAL_STORE_ONLY_PACKAGES


def test_no_other_code_path_writes_an_outcome() -> None:
    """AC-24: outcomes are never auto-updated; only tracking.py touches the column."""
    root = Path(odyssean.__file__).parent
    pattern = re.compile(r"\.c\.outcome|outcome\s*=\s*['\"]|values\([^)]*outcome\s*=")
    offenders = [
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if path.name != "tracking.py"
        and not _is_eval_store_only(path.relative_to(root))
        and pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], offenders
    reaching_cv_store = [
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if _is_eval_store_only(path.relative_to(root))
        and CV_STORE_REFERENCE.search(path.read_text(encoding="utf-8"))
    ]
    assert reaching_cv_store == [], reaching_cv_store


def test_state_changes_never_set_an_outcome(rig: Rig) -> None:
    """AC-24: confirmation, attestation and abandonment leave the outcome empty."""
    rig.add("a1", "direct", State.SUBMIT_UNCONFIRMED)
    mark_submitted(rig.flow, "a1")
    rig.add("a2", "direct", State.FILLED_AWAITING_USER)
    abandon(rig.flow, "a2")
    assert [r.outcome for r in list_applications(rig.engine)] == [None, None]


def test_funnel_counts_by_status_outcome_and_source(rig: Rig) -> None:
    """AC-24: three applications give correct counts on each axis."""
    rig.add("a1", "direct", State.CONFIRMED)
    rig.add("a2", "linkedin_alert", State.USER_ATTESTED)
    rig.add("a3", "direct", State.FILLED_AWAITING_USER)
    record_outcome(rig.engine, rig.audit, "a1", "interview", clock=rig.clock)
    record_outcome(rig.engine, rig.audit, "a2", "no_response", clock=rig.clock)

    result = funnel(rig.engine)

    assert result.total == 3
    assert result.by_status == {"confirmed": 1, "user_attested": 1, "filled_awaiting_user": 1}
    assert result.by_outcome == {"interview": 1, "no_response": 1, "none": 1}
    assert result.by_source == {"direct": 2, "linkedin_alert": 1}


def test_status_history_lists_every_change_with_time(rig: Rig) -> None:
    """FR-24: timestamps for each status change."""
    rig.flow.start(NewApplication("a1", "job-1", "Northwind", "direct", "greenhouse"))
    rig.flow.request_approval("a1")

    history = status_history(rig.engine, "a1")

    assert [(h.from_state, h.to_state) for h in history] == [("planned", "awaiting_approval")]
    assert history[0].at > T0


def test_notes_accumulate_and_are_listed(rig: Rig) -> None:
    """FR-24: user notes are kept in order."""
    rig.add("a1", "direct", State.CONFIRMED)
    add_note(rig.engine, "a1", "Recruiter called", clock=rig.clock)
    add_note(rig.engine, "a1", "Second round booked", clock=rig.clock)
    notes = list_applications(rig.engine)[0].notes or ""
    assert notes.index("Recruiter called") < notes.index("Second round booked")


def test_csv_export_has_no_cv_text_and_escapes_formulas(rig: Rig) -> None:
    """AC-24: plan values never reach the CSV; spreadsheet formulas are defused."""
    rig.add("a1", "direct", State.CONFIRMED)
    with rig.engine.begin() as conn:
        conn.execute(
            insert(application_events).values(
                application_id="a1",
                event_type="plan_saved",
                at=T0,
                detail={"fields": [{"field_id": "summary", "value": SENTINEL}]},
            )
        )
    with rig.engine.begin() as conn:
        conn.execute(update(applications).values(employer="=SUM(1+1)"))

    text = export_csv(rig.engine)

    assert SENTINEL not in text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert rows[0]["application_id"] == "a1"
    assert set(rows[0]) >= {"job_id", "employer", "source_channel", "state", "outcome", "notes"}
    assert rows[0]["employer"] == "'=SUM(1+1)"


def test_abandon_and_mark_submitted(rig: Rig) -> None:
    """FR-23: abandon ends the application; mark-submitted attests, never confirms."""
    rig.add("a1", "direct", State.FILLED_AWAITING_USER)
    rig.add("a2", "direct", State.SUBMIT_UNCONFIRMED)
    rig.add("a3", "direct", State.PLANNED)

    assert abandon(rig.flow, "a1") is State.ABANDONED
    assert mark_submitted(rig.flow, "a2") is State.USER_ATTESTED
    with pytest.raises(IllegalTransitionError):
        mark_submitted(rig.flow, "a3")  # nothing was opened, so nothing can have been submitted


def test_mark_submitted_from_awaiting_user_goes_via_submit_unconfirmed(rig: Rig) -> None:
    """AC-23: a user who submitted and closed the browser is attested, never confirmed."""
    rig.add("a1", "direct", State.FILLED_AWAITING_USER)

    assert mark_submitted(rig.flow, "a1") is State.USER_ATTESTED

    states = [h.to_state for h in status_history(rig.engine, "a1")]
    assert states == ["submit_unconfirmed", "user_attested"]
