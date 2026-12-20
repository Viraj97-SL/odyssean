"""Automatic submission (SPEC-006 section 3.1; FR-15, FR-17, FR-18, FR-19). Off by default.

With `apply.submit_mode = "manual"` (the default) `auto_submit` returns at once: no read, no
record, no click, and the user presses Submit as in SPEC-003. With `auto`, and only after the
approved plan was filled, it makes exactly one click on the form's submit control, then watches
for confirmation evidence with the same `ConfirmationWatcher` that observes a user's own submit.
The state ends `confirmed`, or `submit_unconfirmed` when no confirmation is seen.

It never clicks when any of these holds; each refusal is audited and the form is left to the user:
the responsible-use notice is not acknowledged; the application is not filled and approved; the
site is LinkedIn or Indeed, or the page or the apply link is off the allowlist; a CAPTCHA or
other challenge is present (state `blocked_captcha`); a sensitive question is unanswered or has a
model-chosen answer; an approved value is not on the page as typed; a required field is empty or
has no approved value; a cap or the rate limit is reached; there is not exactly one visible
submit control.

Hard limits: nothing here solves, waits out, reloads or retries a challenge, hides the browser
or works around a login. A challenge before or after the click stops and goes to the user. The
click is made once per application and is never repeated.

The click does not go through `ActionGuard`, which has no click verb by design (SPEC-003 FR-4)
and keeps none: the checks in this module are the only authority for it. Every read still does.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import Engine

from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.allowlist import Allowlist, host_of
from odyssean.apply.approval import ApprovalRequiredError, approved_set_hash, verify_approval
from odyssean.apply.audit import AuditLog
from odyssean.apply.caps import CapGuard, CapRefusalError
from odyssean.apply.fill.base import FillOutcome
from odyssean.apply.fill.botwall import BotWallMonitor, stop_for_bot_wall
from odyssean.apply.fill.engine import read_values
from odyssean.apply.flow.confirm import ConfirmationObserver
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.modes import AUTO, AUTO_ACTOR, notice_acknowledged, record_mode_changes
from odyssean.apply.flow.watch import ConfirmationWatcher
from odyssean.apply.guard import ActionGuard
from odyssean.apply.hosts import is_hard_blocked
from odyssean.apply.mapping.sensitive import SENSITIVE_PREFIX
from odyssean.apply.models import ApplicationPlan
from odyssean.apply.schema.dom_snapshot import register_snapshot_script, take_snapshot
from odyssean.apply.settings import ApplySettings
from odyssean.profile.models import CandidateProfile

_LOG = logging.getLogger(__name__)

ACTION: Final = "auto_submit"
DECISION_EVENT: Final = "orchestrator_decision"
CLICK_FLAG: Final = "auto_submit_click"
CLICK_FAILED_FLAG: Final = "auto_submit_click_failed"
# A real submit control inside a form; a bare button or a link is never pressed.
SUBMIT_CONTROL_SELECTOR: Final = "form input[type=submit], form button[type=submit]"
CONFIRM_WAIT_S: Final = 15.0
CONFIRM_POLL_S: Final = 0.5
NO_CONFIRMATION: Final = "no confirmation page observed"
_AWAITING_EVIDENCE: Final = frozenset({State.FILLED_AWAITING_USER, State.SUBMIT_UNCONFIRMED})


@dataclass(frozen=True)
class AutoSubmitRequest:
    application_id: str
    engine: Engine
    audit: AuditLog
    settings: ApplySettings
    profile: CandidateProfile
    adapter: AtsAdapter
    allowlist: Allowlist
    page: Any  # the Playwright page the approved plan was just filled on
    outcomes: tuple[FillOutcome, ...]  # what the fill of this session did, per field
    pace: Callable[[], None] = lambda: None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    confirm_wait_s: float = CONFIRM_WAIT_S


@dataclass(frozen=True)
class AutoSubmitResult:
    submitted: bool  # True only when the click was made
    state: State
    reason: str | None = None  # a refusal or stop code; None after a clean click


@dataclass
class _Run:
    """What the checks build up on the way to the click."""

    request: AutoSubmitRequest
    flow: HandWrittenFlow
    guard: ActionGuard
    monitor: BotWallMonitor
    plan: ApplicationPlan | None = None
    control: Any = None


_Check = Callable[[_Run], str | None]


def _plan(run: _Run) -> ApplicationPlan:
    if run.plan is None:
        raise RuntimeError("the approval check must run before the plan is read")
    return run.plan


def auto_submit(request: AutoSubmitRequest) -> AutoSubmitResult:
    """Submit the filled application if `submit_mode` is auto and every check passes."""
    flow = HandWrittenFlow(request.engine, request.audit, clock=request.clock)
    if request.settings.submit_mode != AUTO:
        return AutoSubmitResult(False, flow.state_of(request.application_id), "manual_mode")
    guard = ActionGuard(request.allowlist, request.adapter.submit_labels)
    register_snapshot_script(guard)
    run = _Run(request, flow, guard, BotWallMonitor(request.adapter.captcha_indicators))
    request.pace()  # FR-18 pacing comes first, so the checks describe the page that is clicked
    for check in _CHECKS:
        reason = check(run)
        if reason is not None:
            return _refuse(run, reason)
    return _click_and_watch(run)


def _refuse(run: _Run, reason: str) -> AutoSubmitResult:
    app = run.request.application_id
    run.request.audit.append(app, "refusal", meta={"action": ACTION, "reason": reason})
    return AutoSubmitResult(False, run.flow.state_of(app), reason)


# ---- the checks, in order; each returns a refusal code or None --------------------------------


def _check_notice(run: _Run) -> str | None:
    if not notice_acknowledged(run.request.engine):
        return "notice_not_acknowledged"
    record_mode_changes(run.request.audit, run.request.settings)
    return None


def _check_filled_and_approved(run: _Run) -> str | None:
    request = run.request
    if run.flow.state_of(request.application_id) is not State.FILLED_AWAITING_USER:
        return "not_filled"
    try:
        run.plan = verify_approval(
            request.engine,
            request.audit,
            request.application_id,
            request.profile,
            clock=request.clock,
        )
    except ApprovalRequiredError:
        return "not_approved"
    return None


def _check_site(run: _Run) -> str | None:
    urls = (str(_plan(run).apply_url), str(run.request.page.url))
    if any(is_hard_blocked(host_of(url) or "") for url in urls):
        return "blocked_site"
    if not all(run.request.allowlist.permits(url) for url in urls):
        return "host_not_allowlisted"
    return None


def _check_challenge(run: _Run) -> str | None:
    wall = run.monitor.scan_page(run.request.page, run.guard, status=None)
    if wall is None:
        return None
    stop_for_bot_wall(run.flow, run.request.application_id, wall)
    return "challenge"


def _check_sensitive(run: _Run) -> str | None:
    fields = _plan(run).fields
    sensitive = [f for f in fields if (f.rule_id or "").startswith(SENSITIVE_PREFIX)]
    if any(f.status != "ready" for f in sensitive):
        return "sensitive_unanswered"
    if any(f.origin == "llm_answer" for f in sensitive):
        return "sensitive_model_answer"
    return None


def _check_fields(run: _Run) -> str | None:
    """Every approved value was typed and read back, and no required field is left empty."""
    page, guard = run.request.page, run.guard
    ready = {f.field_id for f in _plan(run).fields if f.status == "ready"}
    filled = {o.field_id for o in run.request.outcomes if o.status == "filled"}
    if not ready or not ready <= filled:
        return "approved_value_not_filled"
    snapshot = take_snapshot(page, guard)
    required = {f.name for f in snapshot.logical_fields() if f.required}
    if not required <= ready:
        return "required_field_empty"
    values = read_values(page, guard, snapshot)
    if any(not values[name].strip() for name in required & values.keys()):
        return "required_field_empty"
    return None


def _check_caps(run: _Run) -> str | None:
    request = run.request
    guard = CapGuard(request.engine, request.settings, clock=request.clock)
    try:
        guard.check_can_submit(request.application_id)
    except CapRefusalError as refused:
        return f"cap:{refused.cap}"
    return None


def _check_control(run: _Run) -> str | None:
    control = run.request.page.locator(SUBMIT_CONTROL_SELECTOR)
    if control.count() != 1 or not control.is_visible() or not control.is_enabled():
        return "submit_control_not_unique"
    run.control = control
    return None


_CHECKS: Final[tuple[_Check, ...]] = (
    _check_notice,
    _check_filled_and_approved,
    _check_site,
    _check_challenge,
    _check_sensitive,
    _check_fields,
    _check_caps,
    _check_control,
)


# ---- the one click, then watching -------------------------------------------------------------


def _click_and_watch(run: _Run) -> AutoSubmitResult:
    request, app = run.request, run.request.application_id
    host = host_of(str(request.page.url)) or "unparseable"
    decision = {"action": ACTION, "decision": "submit", "who": AUTO_ACTOR, "host": host}
    request.audit.append(
        app, DECISION_EVENT, meta={**decision, "approved_set_hash": _approved_hash(run)}
    )
    watcher = _watcher(run)
    CapGuard(request.engine, request.settings, clock=request.clock).record_auto_submission(app)
    try:
        run.control.click()
    except Exception as error:  # noqa: BLE001 - Playwright raises its own Error types
        meta = {"flag": CLICK_FAILED_FLAG, "error": type(error).__name__}
        request.audit.append(app, "flag", meta=meta)
        return AutoSubmitResult(False, run.flow.state_of(app), "click_failed")
    request.audit.append(app, "flag", meta={"flag": CLICK_FLAG, "host": host})
    return _await_confirmation(run, watcher)


def _approved_hash(run: _Run) -> str:
    """The approved-set hash the submission rests on (already verified against the plan)."""
    return approved_set_hash(_plan(run), run.request.profile)


def _watcher(run: _Run) -> ConfirmationWatcher:
    request = run.request
    observer = ConfirmationObserver(run.flow, request.audit, request.allowlist, clock=request.clock)
    return ConfirmationWatcher(
        application_id=request.application_id,
        page=request.page,
        adapter=request.adapter,
        allowlist=request.allowlist,
        observer=observer,
    )


def _settle(page: Any) -> None:
    """Let the navigation the click started finish loading before the page is read."""
    try:
        page.wait_for_load_state("load")
    except Exception as error:  # noqa: BLE001 - Playwright raises its own Error types
        _LOG.info("page did not settle after the click: %s", type(error).__name__)


def _challenge_after_click(run: _Run) -> AutoSubmitResult | None:
    """A challenge raised by the click: stop and hand over. Never a second click."""
    app = run.request.application_id
    try:
        wall = run.monitor.scan_page(run.request.page, run.guard, status=None)
    except Exception as error:  # noqa: BLE001 - the page may be closed or mid-navigation
        _LOG.info("challenge scan skipped: %s", type(error).__name__)
        return None
    if wall is None:
        return None
    if run.flow.state_of(app) is State.FILLED_AWAITING_USER:
        stop_for_bot_wall(run.flow, app, wall)
    else:
        meta = {"flag": "challenge_after_click", "kind": wall.kind}
        run.request.audit.append(app, "flag", meta=meta)
    return AutoSubmitResult(True, run.flow.state_of(app), "challenge_after_click")


def _await_confirmation(run: _Run, watcher: ConfirmationWatcher) -> AutoSubmitResult:
    request, app = run.request, run.request.application_id
    deadline = request.monotonic() + request.confirm_wait_s
    _settle(request.page)
    while True:
        stopped = _challenge_after_click(run)
        if stopped is not None:
            return stopped
        watcher.tick()
        state = run.flow.state_of(app)
        if state not in _AWAITING_EVIDENCE or watcher.closed:
            break
        if request.monotonic() >= deadline:
            break
        request.sleep(CONFIRM_POLL_S)
    if state is State.FILLED_AWAITING_USER:
        state = run.flow.conclude(app, State.SUBMIT_UNCONFIRMED, NO_CONFIRMATION)
    return AutoSubmitResult(True, state)
