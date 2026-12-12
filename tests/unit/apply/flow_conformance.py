"""Reusable `ApplyFlow` conformance suite (FR-25, AC-25). Subclass and set `make_flow`.

Every implementation (hand-written now, LangGraph later) must pass these unchanged. Each test
builds a fresh flow over the same store to model a killed and restarted process.
"""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select

from atalanta.apply.audit import AuditLog
from atalanta.apply.flow.machine import IllegalTransitionError, State
from atalanta.apply.flow.protocol import ApplyFlow, NewApplication
from atalanta.apply.store.tables import applications

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = NewApplication("app-1", "job-1", "Northwind Analytics", "greenhouse", "greenhouse")

FlowFactory = Callable[[Engine, AuditLog], ApplyFlow]


class FlowConformance:
    make_flow: FlowFactory

    def _flow(self, engine: Engine) -> ApplyFlow:
        return type(self).make_flow(engine, AuditLog(engine, clock=lambda: NOW))

    def _to_approved(self, flow: ApplyFlow) -> None:
        flow.start(APP)
        flow.request_approval(APP.application_id)
        flow.approve(APP.application_id, "h" * 64)

    def test_open_requires_approval(self, store: Engine) -> None:
        flow = self._flow(store)
        assert flow.start(APP) is State.PLANNED
        with pytest.raises(IllegalTransitionError):
            flow.open_browser(APP.application_id)
        flow.request_approval(APP.application_id)
        with pytest.raises(IllegalTransitionError):
            flow.open_browser(APP.application_id)

    def test_happy_path_to_awaiting_user(self, store: Engine) -> None:
        flow = self._flow(store)
        self._to_approved(flow)
        assert flow.open_browser(APP.application_id) is State.OPENING
        assert flow.begin_fill(APP.application_id) is State.FILLING
        flow.record_filled(APP.application_id, ["first_name", "email"])
        assert flow.finish_fill(APP.application_id) is State.FILLED_AWAITING_USER
        assert AuditLog(store).verify().ok

    def test_kill_at_awaiting_approval_resumes(self, store: Engine) -> None:
        """AC-25: a killed process resumes at awaiting approval and can still approve."""
        flow = self._flow(store)
        flow.start(APP)
        flow.request_approval(APP.application_id)
        restarted = self._flow(store)
        info = restarted.resume(APP.application_id)
        assert info.state is State.AWAITING_APPROVAL
        assert restarted.approve(APP.application_id, "a" * 64) is State.APPROVED

    def test_crash_mid_fill_resumes_at_awaiting_user_without_refill(self, store: Engine) -> None:
        """AC-25: after a browser crash, resume lands at awaiting user and lists filled fields."""
        flow = self._flow(store)
        self._to_approved(flow)
        flow.open_browser(APP.application_id)
        flow.begin_fill(APP.application_id)
        flow.record_filled(APP.application_id, ["first_name", "email"])
        restarted = self._flow(store)
        info = restarted.resume(APP.application_id)
        assert info.state is State.FILLED_AWAITING_USER
        assert info.already_filled == {"first_name", "email"}
        with pytest.raises(IllegalTransitionError):
            restarted.begin_fill(APP.application_id)  # no way back into filling

    def test_captcha_interrupt_and_resume_keeps_filled(self, store: Engine) -> None:
        """AC-25: CAPTCHA stop persists; user resume fills only what is not yet filled."""
        flow = self._flow(store)
        self._to_approved(flow)
        flow.open_browser(APP.application_id)
        flow.begin_fill(APP.application_id)
        flow.record_filled(APP.application_id, ["first_name"])
        assert flow.stop(APP.application_id, State.BLOCKED_CAPTCHA, "challenge") is (
            State.BLOCKED_CAPTCHA
        )
        restarted = self._flow(store)
        info = restarted.resume(APP.application_id)
        assert info.state is State.BLOCKED_CAPTCHA
        assert info.already_filled == {"first_name"}
        assert restarted.begin_fill(APP.application_id) is State.FILLING

    def test_edit_after_approval_forces_reapproval(self, store: Engine) -> None:
        flow = self._flow(store)
        self._to_approved(flow)
        assert flow.invalidate_approval(APP.application_id) is State.AWAITING_APPROVAL
        with pytest.raises(IllegalTransitionError):
            flow.open_browser(APP.application_id)
        with store.connect() as conn:
            stored = conn.execute(select(applications.c.approved_set_hash)).scalar_one()
        assert stored is None

    def test_terminal_states_are_final(self, store: Engine) -> None:
        flow = self._flow(store)
        self._to_approved(flow)
        flow.open_browser(APP.application_id)
        flow.stop(APP.application_id, State.UNSUPPORTED_FORM, "login wall")
        with pytest.raises(IllegalTransitionError):
            flow.begin_fill(APP.application_id)
        assert self._flow(store).resume(APP.application_id).state is State.UNSUPPORTED_FORM

    def test_conclude_records_evidence_hash_not_text(self, store: Engine) -> None:
        flow = self._flow(store)
        self._to_approved(flow)
        flow.open_browser(APP.application_id)
        flow.begin_fill(APP.application_id)
        flow.finish_fill(APP.application_id)
        flow.conclude(APP.application_id, State.CONFIRMED, "CANARY-confirmation-text")
        records = AuditLog(store).records(APP.application_id)
        assert "CANARY-confirmation-text" not in str([r.payload for r in records])
        assert records[-1].event_type == "final_status"
        assert AuditLog(store).verify().ok
