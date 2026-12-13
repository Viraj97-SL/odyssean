"""Privacy page: consent status, the consent wording, grant and revoke (FR-10, FR-12, C77)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from odyssean.privacy.consent import ConsentText
from odyssean.services import privacy as privacy_service
from odyssean.ui.routes.common import app_settings, redirect, render

router = APIRouter()
PRIVACY = "/privacy"


@router.get(PRIVACY, response_class=HTMLResponse)
def privacy_page(request: Request) -> HTMLResponse:
    status = privacy_service.privacy_status(app_settings(request))
    return render(request, "privacy.html", active="privacy", privacy=status)


@router.get("/privacy/consent/{provider}", response_class=HTMLResponse)
def consent_page(request: Request, provider: str) -> HTMLResponse:
    review = privacy_service.review_consent(app_settings(request), provider)
    return render(request, "consent.html", active="privacy", review=review)


@router.post("/privacy/consent/{provider}")
def grant(
    request: Request, provider: str, confirm: Annotated[str, Form()] = ""
) -> RedirectResponse:
    def answer(_text: ConsentText) -> bool:
        return confirm == "yes"

    granted = privacy_service.grant_consent(app_settings(request), provider, prompt=answer)
    return redirect(PRIVACY, "consent_recorded" if granted else "consent_exists")


@router.post("/privacy/revoke/{provider}")
def revoke(request: Request, provider: str) -> RedirectResponse:
    privacy_service.revoke_consent(app_settings(request), provider)
    return redirect(PRIVACY, "consent_revoked")
