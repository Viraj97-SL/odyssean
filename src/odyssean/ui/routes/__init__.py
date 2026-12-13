"""UI routes. Each handler is a thin wrapper over `odyssean.services` (FR-32)."""

from __future__ import annotations

from fastapi import FastAPI

from odyssean.ui.routes import common, cv, jobs, matches, privacy, profile


def install(app: FastAPI) -> None:
    common.install_error_handlers(app)
    app.include_router(cv.router)
    app.include_router(profile.router)
    app.include_router(matches.router)
    app.include_router(jobs.router)
    app.include_router(privacy.router)
