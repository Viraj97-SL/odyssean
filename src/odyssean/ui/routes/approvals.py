"""Approval-queue pages (A56; FR-28, AC-28).

The pages call the same `odyssean.services.apply` functions as `odyssean apply ...`, behind the
same gate (feature flag, then the responsible-use acknowledgement, FR-26). There is no submit,
open or fill route: approving records consent to the exact values and nothing more; the user
opens the form with the CLI and presses Submit themselves. The service module is imported inside
the handlers because it needs the `apply` extra; the base install serves a 503 page instead.
Every state-changing route is POST-only and passes the app-wide CSRF dependency.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Final

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from odyssean.apply.ack import ApplyRefusedError
from odyssean.apply.approval import ApprovalError
from odyssean.apply.flow.machine import IllegalTransitionError, State
from odyssean.config.settings import Settings
from odyssean.domain.errors import OdysseanError

if TYPE_CHECKING:
    from odyssean.services import apply as service

PREFIX: Final = "/apply/approvals"
HASH_SHOWN: Final = 12
_STATUS_REFUSED: Final = 403
_STATUS_NOT_FOUND: Final = 404
_STATUS_CONFLICT: Final = 409
_STATUS_UNAVAILABLE: Final = 503
SettingsLoader = Callable[[], Settings]


class UiError(Exception):
    """A refusal shown as a page; `create_app` registers the handler."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def render_error(request: Request, error: UiError) -> HTMLResponse:
    templates = request.app.state.templates
    context = {"status": error.status, "message": error.message}
    response: HTMLResponse = templates.TemplateResponse(
        request, "apply_error.html", context, status_code=error.status
    )
    return response


def _no_environment(settings: Settings, apply_settings: Any) -> Any:
    raise UiError(_STATUS_REFUSED, "the review page never opens a browser or a form")


@contextmanager
def _session(load_settings: SettingsLoader) -> Iterator[service.ApplyContext]:
    """The CLI's gate, non-interactive: an unacknowledged notice is refused, never prompted."""
    try:
        from odyssean.services import apply as service
    except ImportError as error:
        raise UiError(
            _STATUS_UNAVAILABLE, "assisted apply needs the `apply` extra to be installed"
        ) from error
    try:
        with service.apply_session(
            load_settings(),
            _no_environment,
            interactive=False,
            show=lambda _text: None,
            confirm=lambda: False,
        ) as ctx:
            yield ctx
    except ApplyRefusedError as error:
        raise UiError(_STATUS_REFUSED, str(error)) from error
    except (OdysseanError, ApprovalError, IllegalTransitionError) as error:
        missing = str(error).startswith("no such application")
        raise UiError(_STATUS_NOT_FOUND if missing else _STATUS_CONFLICT, str(error)) from error


def _services() -> Any:
    from odyssean.services import apply as service

    return service


def _page(request: Request, name: str, context: dict[str, Any]) -> HTMLResponse:
    response: HTMLResponse = request.app.state.templates.TemplateResponse(request, name, context)
    return response


def _back(application_id: str) -> RedirectResponse:
    return RedirectResponse(f"{PREFIX}/{application_id}", status_code=303)


def approvals_router(load_settings: SettingsLoader) -> APIRouter:
    router = APIRouter(prefix=PREFIX)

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
        context = {
            "report": report,
            "rows": rows,
            "can_decide": report.application.state == State.AWAITING_APPROVAL.value,
        }
        return _page(request, "apply_review.html", context)

    @router.get("/{application_id}/audit", response_class=HTMLResponse)
    def audit(request: Request, application_id: str) -> HTMLResponse:
        with _session(load_settings) as ctx:
            svc = _services()
            records = svc.audit_records(ctx, application_id)
            verified = svc.verify_audit(ctx)
        shown = [
            {
                "seq": r.seq,
                "event": r.event_type,
                "at": r.at.isoformat(timespec="seconds"),
                "hash": r.hash[:HASH_SHOWN],
                "payload": json.dumps(r.payload, sort_keys=True, default=str),
            }
            for r in records
        ]
        context = {"application_id": application_id, "records": shown, "verified": verified}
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

    @router.post("/{application_id}/reject")
    def reject_plan(application_id: str) -> Response:
        with _session(load_settings) as ctx:
            _services().abandon_application(ctx, application_id)
        return _back(application_id)

    return router
