"""Job detail page: explanation, gaps and evidence in context (FR-23, FR-25, FR-30, C78)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from odyssean.services import match as match_service
from odyssean.ui.context import snippet_around
from odyssean.ui.routes.common import app_settings, render
from odyssean.ui.routes.matches import jobs_db_guard

router = APIRouter()


@router.get("/jobs/{job_id:path}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: str) -> HTMLResponse:
    settings = app_settings(request)
    with jobs_db_guard():
        result = match_service.explain_match(settings, job_id)
    reasons = result.match.detail.get("degraded_reasons", []) if result.match else []
    return render(
        request,
        "job.html",
        active="matches",
        result=result,
        job=result.job,
        reasons=reasons,
        corpus=match_service.corpus_status(settings),
        around=lambda span: snippet_around(result.job.description_text, span),
        back=f"/jobs/{quote(result.job.job_id, safe='/')}",
    )
