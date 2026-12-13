"""UI application factory (FR-31). Server-rendered Jinja2, no third-party assets, no telemetry."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from odyssean.config.settings import CVSettings, Settings, UISettings, load_settings
from odyssean.ui.csrf import CsrfSigner
from odyssean.ui.routes.approvals import UiError, approvals_router, render_error
from odyssean.ui.security import HostGuard, SecurityHeaders, allowed_hosts, csrf_protect
from odyssean.ui.uploads import UploadLimit, upload_router

TEMPLATES_DIR: Final = Path(__file__).parent / "templates"
STATIC_DIR: Final = Path(__file__).parent / "static"


def create_app(
    settings: UISettings,
    *,
    extra_hosts: Iterable[str] = (),
    cv_limits: CVSettings | None = None,
    apply_settings: Settings | None = None,
) -> FastAPI:
    """Build the app. Middleware order: security headers outermost, then the Host check, then
    the upload size limit (which must run before the CSRF dependency reads any form)."""
    limits = cv_limits or CVSettings()
    app = FastAPI(
        title="Odyssean",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(csrf_protect)],
    )
    hosts = allowed_hosts(settings.host, extra_hosts)
    signer = CsrfSigner()
    templates = Jinja2Templates(directory=TEMPLATES_DIR)
    templates.env.globals["csrf_token"] = signer.issue
    app.state.csrf = signer
    app.state.templates = templates
    app.state.hosts = hosts
    app.state.port = settings.port

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "index.html", {})

    app.include_router(upload_router(limits))
    app.include_router(approvals_router(lambda: apply_settings or load_settings()))
    app.add_exception_handler(UiError, lambda request, error: render_error(request, error))
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")  # no CDN (FR-31)
    app.add_middleware(UploadLimit, limits=limits)
    app.add_middleware(HostGuard, hosts=hosts, port=settings.port)
    app.add_middleware(SecurityHeaders)
    return app
