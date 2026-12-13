"""UI routes. Each handler is a thin wrapper over `odyssean.services` (FR-32)."""

from __future__ import annotations

from fastapi import FastAPI

from odyssean.ui.routes import common, cv, profile


def install(app: FastAPI) -> None:
    common.install_error_handlers(app)
    app.include_router(cv.router)
    app.include_router(profile.router)
