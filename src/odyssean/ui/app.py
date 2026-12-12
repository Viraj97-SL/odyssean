"""UI application factory (FR-31). Server-rendered Jinja2, no third-party assets, no telemetry."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from odyssean.config.settings import UISettings
from odyssean.ui.csrf import CsrfSigner
from odyssean.ui.security import HostGuard, SecurityHeaders, allowed_hosts, csrf_protect

TEMPLATES_DIR: Final = Path(__file__).parent / "templates"
STATIC_DIR: Final = Path(__file__).parent / "static"


def create_app(settings: UISettings, *, extra_hosts: Iterable[str] = ()) -> FastAPI:
    """Build the app. Middleware order: security headers outermost, then the Host check."""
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

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")  # no CDN (FR-31)
    app.add_middleware(HostGuard, hosts=hosts, port=settings.port)
    app.add_middleware(SecurityHeaders)
    return app
