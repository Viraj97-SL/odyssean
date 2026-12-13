"""`apply open --fill` as a service function (A53; FR-2, FR-20, FR-25; AC-2, AC-20, AC-25).

The order is fixed: a valid approval (else `ApprovalRequiredError`, exit code 3), the launch
policy (a visible browser unless the localhost harness asks otherwise), then one page load, the
bot-wall and unsupported-form checks, and the fill of the approved `ready` values only. The flow
ends in `filled_awaiting_user`; the browser stays open for the user, who reviews and presses
Submit themselves. This module has no submit, click or key-press step: the only page writes are
the `ActionGuard`-approved fill verbs of the fill layer.

A process killed mid-flow leaves the application in `opening` or `filling`. Calling this again
recovers it to `filled_awaiting_user`, reopens the page and types nothing, because what was
already filled stays filled and the user takes over.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine

from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.allowlist import Allowlist, host_of
from odyssean.apply.approval import verify_approval
from odyssean.apply.audit import AuditLog
from odyssean.apply.browser_guard import NavigationEscape, NavigationWatch, install_navigation_guard
from odyssean.apply.fill.base import FillOutcome
from odyssean.apply.fill.botwall import (
    AutomationHalted,
    BotWallMonitor,
    stop_for_bot_wall,
)
from odyssean.apply.fill.choice import ChoiceFiller, ChoiceItem, DateItem
from odyssean.apply.fill.engine import DATE_TYPES, TEXT_TYPES, FillEngine, FillItem
from odyssean.apply.fill.unsupported import (
    ManualFallback,
    assess_rescan,
    assess_snapshot,
    stop_unsupported,
)
from odyssean.apply.fill.upload import (
    UploadFiller,
    UploadItem,
    register_file_names_script,
)
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import TERMINAL_STATES, State
from odyssean.apply.guard import Action, ActionGuard
from odyssean.apply.launch import LaunchSpec, build_launch_spec
from odyssean.apply.mapping.rules import FILE_COVER_LETTER, FILE_CV
from odyssean.apply.models import ApplicationPlan, FieldPlan
from odyssean.apply.navigation import NavigationGuard, NavigationVerdict
from odyssean.apply.schema.dom_snapshot import (
    DomSnapshot,
    SnapshotField,
    register_snapshot_script,
    take_snapshot,
)
from odyssean.profile.models import CandidateProfile

_REOPEN_STATES: Final = frozenset({State.OPENING, State.FILLING, State.FILLED_AWAITING_USER})
_CHOICE_TYPES: Final = frozenset({"select-one", "radio", "checkbox"})


class OpenError(RuntimeError):
    """The application cannot be opened in its current state (not an approval problem)."""


@dataclass(frozen=True)
class BrowserSession:
    """A launched browser page and the way to close it; the caller owns its lifetime."""

    page: Any
    close: Callable[[], None]
    context: Any = None  # the Playwright context; the navigation guard is installed on it


BrowserOpener = Callable[[LaunchSpec], BrowserSession]


@dataclass(frozen=True)
class CvFile:
    """The stored CV and the hash recorded for it (checked before it is attached)."""

    path: Path
    sha256: str


@dataclass(frozen=True)
class OpenRequest:
    application_id: str
    engine: Engine
    audit: AuditLog
    profile: CandidateProfile
    adapter: AtsAdapter
    allowlist: Allowlist
    opener: BrowserOpener
    staging_dir: Path
    cv: CvFile | None = None
    cover_letter: Path | None = None
    harness_headless: bool = False  # only the localhost test harness may set this (FR-3)
    pace: Callable[[], None] = lambda: None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)


@dataclass(frozen=True)
class OpenResult:
    state: State
    session: BrowserSession
    resumed: bool = False
    already_filled: frozenset[str] = frozenset()
    outcomes: tuple[FillOutcome, ...] = ()
    fallback: ManualFallback | None = None
    violations: tuple[NavigationVerdict, ...] = ()  # off-allowlist navigations that were blocked


@dataclass
class _Items:
    text: list[FillItem] = field(default_factory=list)
    dates: list[DateItem] = field(default_factory=list)
    choices: list[ChoiceItem] = field(default_factory=list)
    uploads: list[UploadItem] = field(default_factory=list)


def open_and_fill(request: OpenRequest) -> OpenResult:
    """Open the approved application and fill it; never submits. See the module docstring."""
    flow = HandWrittenFlow(request.engine, request.audit, clock=request.clock)
    state = flow.state_of(request.application_id)
    plan = verify_approval(
        request.engine, request.audit, request.application_id, request.profile, clock=request.clock
    )
    if state in _REOPEN_STATES:
        return _reopen(request, flow, plan)
    if state is not State.APPROVED:
        raise OpenError(f"cannot open an application in state {state.value}")
    return _open_fresh(request, flow, plan)


def _spec(request: OpenRequest, plan: ApplicationPlan) -> LaunchSpec:
    return build_launch_spec(
        str(plan.apply_url), request.allowlist, harness_headless=request.harness_headless
    )


def _launch(request: OpenRequest, flow: HandWrittenFlow, spec: LaunchSpec) -> BrowserSession:
    try:
        return request.opener(spec)
    except BaseException:
        flow.stop(request.application_id, State.FAILED, "browser_launch_failed")
        raise


def _guard(request: OpenRequest) -> ActionGuard:
    guard = ActionGuard(request.allowlist, request.adapter.submit_labels)
    register_snapshot_script(guard)
    register_file_names_script(guard)
    return guard


def _watched(
    request: OpenRequest, session: BrowserSession
) -> tuple[BrowserSession, NavigationWatch]:
    """Install the navigation guard on the session's context (FR-1, T-44); closing removes it."""
    context = session.context if session.context is not None else session.page.context
    watch = install_navigation_guard(context, NavigationGuard(request.allowlist))

    def close() -> None:
        watch.uninstall()
        session.close()

    return BrowserSession(session.page, close, context), watch


def _navigate(page: Any, guard: ActionGuard, url: str, watch: NavigationWatch) -> int | None:
    guard.authorize(Action("navigate", url=url))
    try:
        response = page.goto(url)
    except Exception:
        watch.raise_if_violated()  # an aborted off-list hop surfaces as a failed load
        raise
    watch.raise_if_violated()
    return None if response is None else int(response.status)


def _stop_escape(
    request: OpenRequest, flow: HandWrittenFlow, session: BrowserSession, watch: NavigationWatch
) -> OpenResult:
    """The page tried to leave the allowlist: record it, stop, leave the browser to the user."""
    app = request.application_id
    for verdict in watch.violations:
        host = host_of(verdict.url) or "unparseable"
        meta = {"flag": "navigation_blocked", "kind": verdict.kind, "host": host}
        request.audit.append(app, "flag", meta=meta)
    state = flow.state_of(app)
    if state not in TERMINAL_STATES:
        state = flow.stop(app, State.FAILED, "left_allowlist")
    return OpenResult(state, session, violations=watch.violations)


def _reopen(request: OpenRequest, flow: HandWrittenFlow, plan: ApplicationPlan) -> OpenResult:
    """Crash recovery: land at awaiting user, show the page again, type nothing."""
    spec = _spec(request, plan)
    info = flow.resume(request.application_id)
    session, watch = _watched(request, request.opener(spec))
    try:
        _navigate(session.page, _guard(request), str(plan.apply_url), watch)
    except NavigationEscape:
        return _stop_escape(request, flow, session, watch)
    request.audit.append(request.application_id, "browser_opened", meta={"resumed": True})
    return OpenResult(info.state, session, resumed=True, already_filled=info.already_filled)


def _open_fresh(request: OpenRequest, flow: HandWrittenFlow, plan: ApplicationPlan) -> OpenResult:
    app = request.application_id
    spec = _spec(request, plan)
    flow.open_browser(app)
    session, watch = _watched(request, _launch(request, flow, spec))
    guard = _guard(request)
    monitor = BotWallMonitor(request.adapter.captcha_indicators)
    try:
        stopped = _inspect(request, flow, plan, session, guard, monitor, watch)
        if stopped is not None:
            return stopped
        return _fill(request, flow, plan, session, guard, monitor, watch)
    except AutomationHalted:
        wall = monitor.wall
        if wall is not None and flow.state_of(app) is not State.BLOCKED_CAPTCHA:
            stop_for_bot_wall(flow, app, wall)
        return OpenResult(flow.state_of(app), session)
    except NavigationEscape:
        return _stop_escape(request, flow, session, watch)


def _read_page(page: Any, guard: ActionGuard) -> tuple[str, str]:
    guard.authorize(Action("read"))
    return str(page.title()), str(page.inner_text("body"))


def _inspect(
    request: OpenRequest,
    flow: HandWrittenFlow,
    plan: ApplicationPlan,
    session: BrowserSession,
    guard: ActionGuard,
    monitor: BotWallMonitor,
    watch: NavigationWatch,
) -> OpenResult | None:
    """Load the page and decide whether filling may start; a stop result ends the flow."""
    app, page, url = request.application_id, session.page, str(plan.apply_url)
    status = _navigate(page, guard, url, watch)
    if not request.allowlist.permits(str(page.url)):
        flow.stop(app, State.FAILED, "left_allowlist")
        return OpenResult(State.FAILED, session)
    wall = monitor.scan_page(page, guard, status=status)
    if wall is not None:
        return OpenResult(stop_for_bot_wall(flow, app, wall), session)
    title, text = _read_page(page, guard)
    verdict = assess_snapshot(take_snapshot(page, guard), title=title, text=text)
    if verdict is None:
        return None
    fallback = stop_unsupported(flow, app, verdict, apply_url=url, monitor=monitor)
    return OpenResult(fallback.state, session, fallback=fallback)


def _fill(
    request: OpenRequest,
    flow: HandWrittenFlow,
    plan: ApplicationPlan,
    session: BrowserSession,
    guard: ActionGuard,
    monitor: BotWallMonitor,
    watch: NavigationWatch,
) -> OpenResult:
    app, page = request.application_id, session.page
    before = take_snapshot(page, guard)
    flow.begin_fill(app)
    engine = FillEngine(
        page,
        guard,
        monitor,
        flow=flow,
        audit=request.audit,
        application_id=app,
        pace=lambda: _pace(request, watch),
    )
    items = _items(plan, before, request)
    outcomes = _run_fillers(engine, items, before, request)
    watch.raise_if_violated()
    wall = monitor.scan_page(page, guard, status=None)
    if wall is not None:
        return OpenResult(stop_for_bot_wall(flow, app, wall), session, outcomes=tuple(outcomes))
    verdict = assess_rescan(before, take_snapshot(page, guard))
    if verdict is not None:
        url = str(plan.apply_url)
        fallback = stop_unsupported(flow, app, verdict, apply_url=url, monitor=monitor)
        return OpenResult(fallback.state, session, outcomes=tuple(outcomes), fallback=fallback)
    return OpenResult(flow.finish_fill(app), session, outcomes=tuple(outcomes))


def _pace(request: OpenRequest, watch: NavigationWatch) -> None:
    """Before every write: the caller's pacing, then stop at once if a page left the allowlist."""
    request.pace()
    watch.raise_if_violated()


def _run_fillers(
    engine: FillEngine, items: _Items, snapshot: DomSnapshot, request: OpenRequest
) -> list[FillOutcome]:
    choices = ChoiceFiller(engine)
    uploads = UploadFiller(engine, request.staging_dir)
    return [
        *engine.fill_text(items.text, snapshot),
        *choices.fill_dates(items.dates, snapshot),
        *choices.fill_choices(items.choices, snapshot),
        *uploads.fill_files(items.uploads, snapshot),
    ]


def _items(plan: ApplicationPlan, snapshot: DomSnapshot, request: OpenRequest) -> _Items:
    """Sort the plan's `ready` fields into fill items by the control each one is on the page."""
    by_name: dict[str, SnapshotField] = {}
    for member in snapshot.fields:
        by_name.setdefault(member.name, member)
    items = _Items()
    for planned in plan.fields:
        if planned.status == "ready" and planned.value is not None:
            _add(items, planned, by_name.get(planned.field_id), request)
    return items


def _add(
    items: _Items, planned: FieldPlan, member: SnapshotField | None, request: OpenRequest
) -> None:
    name, value = planned.field_id, planned.value
    kind = member.type if member is not None else "text"
    if kind == "file":
        _add_upload(items, planned, request)
    elif kind in _CHOICE_TYPES:
        items.choices.append(
            ChoiceItem(name, name, value if isinstance(value, str) else tuple(value or ()))
        )
    elif isinstance(value, str) and kind in DATE_TYPES:
        items.dates.append(DateItem(name, name, value))
    elif isinstance(value, str) and (kind in TEXT_TYPES or member is None):
        items.text.append(FillItem(name, name, value))


def _add_upload(items: _Items, planned: FieldPlan, request: OpenRequest) -> None:
    name = planned.field_id
    if planned.rule_id == FILE_CV and request.cv is not None:
        items.uploads.append(UploadItem(name, name, "cv", request.cv.path, request.cv.sha256))
    elif planned.rule_id == FILE_COVER_LETTER and request.cover_letter is not None:
        items.uploads.append(UploadItem(name, name, "cover_letter", request.cover_letter))
