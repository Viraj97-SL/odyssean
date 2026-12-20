"""Apply pages: notice, plan, review, approve, open and fill, track (SPEC-003 FR-28; SPEC-006 FR-1
to FR-5).

Every handler calls the same `odyssean.services.apply` function as the matching `odyssean apply`
command, behind the same gate (feature flag, then the responsible-use notice), so the whole flow
can be done here or in the terminal. The UI never submits: `open` starts the visible browser on a
worker thread (`services.apply_fill`) and the user presses Submit there. The service is imported
inside the handlers because it needs the `apply` extra; the base install serves a 503 page instead.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Final

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from odyssean.apply.ack import NOTICE_TEXT, ApplyRefusedError, NoticeNotAcknowledgedError
from odyssean.apply.approval import ApprovalError
from odyssean.apply.flow.machine import TERMINAL_STATES, IllegalTransitionError, State
from odyssean.apply.settings import ApplySettings
from odyssean.apply.tracking import OUTCOMES, OutcomeRefusedError
from odyssean.config.settings import Settings
from odyssean.domain.errors import OdysseanError

if TYPE_CHECKING:
    from odyssean.services import apply as service

APPLY: Final = "/apply"
PREFIX: Final = "/apply/approvals"
NOTICE_PATH: Final = "/apply/notice"
HASH_SHOWN: Final = 16
_STATUS_REFUSED: Final = 403
_STATUS_NOT_FOUND: Final = 404
_STATUS_CONFLICT: Final = 409
_STATUS_UNAVAILABLE: Final = 503
_SEE_OTHER: Final = 303
_EXTRA_MISSING: Final = "assisted apply needs the `apply` extra to be installed"
_OPENABLE: Final = frozenset({State.APPROVED.value, State.OPENING.value, State.FILLING.value})
_ATTESTABLE: Final = frozenset({State.FILLED_AWAITING_USER.value, State.SUBMIT_UNCONFIRMED.value})
_DONE: Final = frozenset({State.CONFIRMED.value, State.USER_ATTESTED.value})
_TERMINAL: Final = frozenset(s.value for s in TERMINAL_STATES)
SettingsLoader = Callable[[], Settings]
EnvFactory = Callable[[Settings, ApplySettings], Any]


class UiError(Exception):
    """A refusal shown as a page; `create_app` registers the handler."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class NoticeRequiredError(Exception):
    """The notice is not accepted yet: the browser is sent to the notice page."""


def render_error(request: Request, error: UiError) -> HTMLResponse:
    templates = request.app.state.templates
    context = {"status": error.status, "message": error.message}
    response: HTMLResponse = templates.TemplateResponse(
        request, "apply_error.html", context, status_code=error.status
    )
    return response


def notice_redirect(_request: Request, _error: NoticeRequiredError) -> RedirectResponse:
    return RedirectResponse(NOTICE_PATH, status_code=_SEE_OTHER)


def _no_environment(settings: Settings, apply_settings: ApplySettings) -> Any:
    raise UiError(_STATUS_REFUSED, "this page does not open a browser or a form")


def _reader_environment(settings: Settings, apply_settings: ApplySettings) -> Any:
    """The allowlist, adapters and form readers a plan needs; nothing here waits on a browser."""
    from odyssean.services.apply_env import production_environment

    return production_environment(
        settings, apply_settings, wait_for_user=lambda _session, _tick: None
    )


def _services() -> Any:
    try:
        from odyssean.services import apply as service
    except ImportError as error:
        raise UiError(_STATUS_UNAVAILABLE, _EXTRA_MISSING) from error
    return service


@contextmanager
def _session(
    load_settings: SettingsLoader, env_factory: EnvFactory = _no_environment
) -> Iterator[service.ApplyContext]:
    """The CLI's gate, non-interactive: an unaccepted notice sends the user to the notice page."""
    svc = _services()
    try:
        with svc.apply_session(
            load_settings(),
            env_factory,
            interactive=False,
            show=lambda _text: None,
            confirm=lambda: False,
        ) as ctx:
            yield ctx
    except NoticeNotAcknowledgedError as error:
        raise NoticeRequiredError from error
    except ApplyRefusedError as error:
        raise UiError(_STATUS_REFUSED, str(error)) from error
    except (OdysseanError, ApprovalError, IllegalTransitionError, OutcomeRefusedError) as error:
        missing = str(error).startswith("no such application")
        raise UiError(_STATUS_NOT_FOUND if missing else _STATUS_CONFLICT, str(error)) from error


def _page(request: Request, name: str, context: dict[str, Any]) -> HTMLResponse:
    response: HTMLResponse = request.app.state.templates.TemplateResponse(request, name, context)
    return response


def _back(application_id: str) -> RedirectResponse:
    return RedirectResponse(f"{PREFIX}/{application_id}", status_code=_SEE_OTHER)


def _audit_rows(records: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "seq": r.seq,
            "event": r.event_type,
            "at": r.at.isoformat(timespec="seconds"),
            "hash": r.hash[:HASH_SHOWN],
            "payload": json.dumps(r.payload, sort_keys=True, default=str),
        }
        for r in records
    ]


def _review_context(report: Any, rows: list[dict[str, object]], job: Any) -> dict[str, Any]:
    state = report.application.state
    running = job is not None and job.running
    return {
        "report": report,
        "rows": rows,
        "can_decide": state == State.AWAITING_APPROVAL.value,
        "can_open": state in _OPENABLE and not running,
        "can_attest": state in _ATTESTABLE and not running,
        "can_record_outcome": state in _DONE,
        "can_abandon": state not in _TERMINAL and state != State.AWAITING_APPROVAL.value,
        "outcomes": OUTCOMES,
        "job": job,
        "running": running,
    }


def entry_router(load_settings: SettingsLoader) -> APIRouter:
    """The notice and "plan this job": the two steps that used to need a terminal."""
    router = APIRouter(prefix=APPLY)

    @router.get("/notice", response_class=HTMLResponse)
    def notice(request: Request) -> HTMLResponse:
        try:
            accepted = _services().notice_acknowledged(load_settings())
        except ApplyRefusedError as error:
            raise UiError(_STATUS_REFUSED, str(error)) from error
        context = {"lines": NOTICE_TEXT.splitlines(), "accepted": accepted}
        return _page(request, "apply_notice.html", context)

    @router.post("/notice")
    def accept_notice() -> Response:
        try:
            _services().acknowledge_notice(load_settings())
        except ApplyRefusedError as error:
            raise UiError(_STATUS_REFUSED, str(error)) from error
        return RedirectResponse(PREFIX, status_code=_SEE_OTHER)

    @router.post("/plan")
    async def plan(job_id: str = Form(...), override_duplicate: str = Form("")) -> Response:
        with _session(load_settings, _reader_environment) as ctx:
            svc = _services()
            outcome = await svc.plan_job(ctx, job_id, override_duplicate=bool(override_duplicate))
            if outcome.result.plan is None:
                reasons = "; ".join(svc.describe_blockers(outcome.result.blockers))
                raise UiError(_STATUS_CONFLICT, f"this job could not be planned: {reasons}")
        return _back(outcome.result.plan.application_id)

    return router


def approvals_router(load_settings: SettingsLoader) -> APIRouter:
    router = APIRouter(prefix=PREFIX)
    jobs_holder: dict[str, Any] = {}

    def fill_jobs() -> Any:
        if "jobs" not in jobs_holder:
            from odyssean.services.apply_fill import FillJobs

            jobs_holder["jobs"] = FillJobs()
        return jobs_holder["jobs"]

    @router.get("", response_class=HTMLResponse)
    def queue(request: Request) -> HTMLResponse:
        with _session(load_settings) as ctx:
            rows = _services().list_all(ctx)
        pending = [r for r in rows if r.state == State.AWAITING_APPROVAL.value]
        others = [r for r in rows if r.state != State.AWAITING_APPROVAL.value]
        return _page(request, "apply_queue.html", {"pending": pending, "others": others})

    @router.get("/{application_id}", response_class=HTMLResponse)
    def review(request: Request, application_id: str) -> HTMLResponse:
        with _session(load_settings) as ctx:
            svc = _services()
            report = svc.application_status(ctx, application_id)
            rows = svc.review_rows(ctx, application_id)
        context = _review_context(report, rows, fill_jobs().get(application_id))
        return _page(request, "apply_review.html", context)

    @router.get("/{application_id}/audit", response_class=HTMLResponse)
    def audit(request: Request, application_id: str) -> HTMLResponse:
        with _session(load_settings) as ctx:
            svc = _services()
            records = svc.audit_records(ctx, application_id)
            verified = svc.verify_audit(ctx)
        context = {
            "application_id": application_id,
            "records": _audit_rows(records),
            "verified": verified,
        }
        return _page(request, "apply_audit.html", context)

    @router.post("/{application_id}/approve")
    def approve(application_id: str) -> Response:
        with _session(load_settings) as ctx:
            _services().approve_application(ctx, application_id)
        return _back(application_id)

    @router.post("/{application_id}/reject-field")
    def reject_field(application_id: str, field_id: str = Form(...)) -> Response:
        with _session(load_settings) as ctx:
            _services().revise_plan(ctx, application_id, rejects=[field_id])
        return _back(application_id)

    @router.post("/{application_id}/edit-field")
    def edit_field(
        application_id: str, field_id: str = Form(...), value: str = Form("")
    ) -> Response:
        with _session(load_settings) as ctx:
            _services().revise_plan(ctx, application_id, edits={field_id: value})
        return _back(application_id)

    @router.post("/{application_id}/reject")
    def reject_plan(application_id: str) -> Response:
        with _session(load_settings) as ctx:
            _services().abandon_application(ctx, application_id)
        return _back(application_id)

    @router.post("/{application_id}/open")
    def open_and_fill(application_id: str) -> Response:
        from odyssean.services import apply_fill

        with _session(load_settings) as ctx:
            apply_fill.start_fill(fill_jobs(), ctx, application_id)
        return _back(application_id)

    @router.post("/{application_id}/mark-submitted")
    def mark_submitted(application_id: str) -> Response:
        with _session(load_settings) as ctx:
            _services().attest_submitted(ctx, application_id)
        return _back(application_id)

    @router.post("/{application_id}/outcome")
    def outcome(application_id: str, result: str = Form(...)) -> Response:
        with _session(load_settings) as ctx:
            _services().set_outcome(ctx, application_id, result)
        return _back(application_id)

    return router
