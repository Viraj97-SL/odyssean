"""UI routes. Each handler is a thin wrapper over `odyssean.services` (FR-32)."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import FastAPI

from odyssean.config.settings import Settings
from odyssean.ui.routes import common, cv, jobs, label, matches, privacy, profile
from odyssean.ui.routes.approvals import (
    NoticeRequiredError,
    UiError,
    approvals_router,
    entry_router,
    notice_redirect,
    render_error,
)
from odyssean.ui.routes.runs import runs_router


def install(app: FastAPI, load_apply_settings: Callable[[], Settings]) -> None:
    common.install_error_handlers(app)
    app.add_exception_handler(UiError, lambda request, error: render_error(request, error))
    app.add_exception_handler(
        NoticeRequiredError, lambda request, error: notice_redirect(request, error)
    )
    app.include_router(entry_router(load_apply_settings))
    app.include_router(cv.router)
    app.include_router(profile.router)
    app.include_router(matches.router)
    app.include_router(jobs.router)
    app.include_router(privacy.router)
    app.include_router(label.router)
    app.include_router(approvals_router(load_apply_settings))
    app.include_router(runs_router(load_apply_settings))
