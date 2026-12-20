"""Shared helpers for UI routes: rendering, settings, notices and error pages."""

from __future__ import annotations

from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.templating import Jinja2Templates

from odyssean.config.settings import Settings, load_settings
from odyssean.domain.errors import (
    ConfigurationError,
    CVParseError,
    CVTooLarge,
    CVUnsupportedType,
    CVValidationError,
    MatchRunAborted,
    OdysseanError,
    ProfileEditConflict,
    ProfileNotFound,
)
from odyssean.privacy.consent import ConsentRefusedError
from odyssean.privacy.gate import GateBlockedError
from odyssean.storage.runs import RunAlreadyActiveError

SEE_OTHER: Final = 303
NOTICES: Final[dict[str, str]] = {
    "cv_added": "CV stored and parsed.",
    "skill_added": "Skill added.",
    "skill_removed": "Skill removed.",
    "role_removed": "Role removed.",
    "education_removed": "Education entry removed.",
    "prefs_saved": "Preferences saved.",
    "cv_deleted": "CV deleted, with everything derived from it.",
    "match_done": "Matching finished.",
    "marked_dismissed": "Job dismissed.",
    "marked_saved": "Job saved.",
    "marked_clear": "Mark removed.",
    "consent_recorded": "Consent recorded.",
    "consent_exists": "You had already consented to the current text.",
    "consent_revoked": "Consent revoked.",
}
_STATUS: Final[tuple[tuple[type[BaseException], int], ...]] = (
    (CVTooLarge, 413),
    (CVUnsupportedType, 415),
    (CVValidationError, 422),
    (CVParseError, 422),
    (ProfileNotFound, 404),
    (ProfileEditConflict, 409),
    (ConsentRefusedError, 403),
    (GateBlockedError, 403),
    (MatchRunAborted, 409),
    (RunAlreadyActiveError, 409),
    (ConfigurationError, 400),
    (OdysseanError, 400),
)


def app_settings(request: Request) -> Settings:
    """The settings the app was built with, else the user's own (read per request)."""
    configured: Settings | None = request.app.state.app_settings
    return configured if configured is not None else load_settings()


def render(
    request: Request, name: str, *, status: int = 200, active: str = "", **context: Any
) -> HTMLResponse:
    templates: Jinja2Templates = request.app.state.templates
    notice = NOTICES.get(request.query_params.get("notice", ""))
    base = {
        "active": active,
        "notice": notice,
        "labelling": app_settings(request).features.labelling,
        "apply_enabled": app_settings(request).features.assisted_apply,
    }
    return templates.TemplateResponse(request, name, {**base, **context}, status_code=status)


def redirect(path: str, notice: str | None = None) -> RedirectResponse:
    joiner = "&" if "?" in path else "?"
    target = f"{path}{joiner}notice={notice}" if notice else path
    return RedirectResponse(target, status_code=SEE_OTHER)


def status_for(exc: BaseException) -> int:
    return next((code for kind, code in _STATUS if isinstance(exc, kind)), 500)


def install_error_handlers(app: FastAPI) -> None:
    async def handle(request: Request, exc: Exception) -> HTMLResponse:
        return render(request, "error.html", status=status_for(exc), message=str(exc), back="/")

    for kind, _ in _STATUS:
        app.add_exception_handler(kind, handle)  # type: ignore[arg-type]
