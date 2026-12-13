"""CV page: upload with the parse report, and delete (FR-1, FR-6, FR-7, FR-30)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse

from odyssean.domain.errors import ProfileEditConflict, ProfileNotFound
from odyssean.profile.models import CandidateProfile
from odyssean.services import cv as cv_service
from odyssean.ui.routes.common import app_settings, redirect, render

router = APIRouter()
BYTES_PER_MB = 1024 * 1024


def _stored_profile(request: Request) -> CandidateProfile | None:
    try:
        return cv_service.show_profile(app_settings(request))[1]
    except ProfileNotFound:
        return None


def _page(request: Request, *, conflict: bool = False, status: int = 200) -> HTMLResponse:
    settings = app_settings(request)
    return render(
        request,
        "cv.html",
        status=status,
        active="cv",
        conflict=conflict,
        profile=_stored_profile(request),
        max_mb=settings.cv.max_bytes // BYTES_PER_MB,
    )


@router.get("/cv", response_class=HTMLResponse)
def cv_page(request: Request) -> HTMLResponse:
    return _page(request)


@router.post("/cv", response_model=None)
async def upload_cv(
    request: Request,
    file: Annotated[UploadFile, File()],
    replace_edits: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    settings = app_settings(request)
    data = await file.read(settings.cv.max_bytes + 1)  # one byte over is refused as too large
    try:
        await run_in_threadpool(
            cv_service.add_cv_bytes,
            settings,
            data,
            file.filename or "",
            confirm_overwrite=replace_edits == "yes",
        )
    except ProfileEditConflict:
        return _page(request, conflict=True, status=409)
    return redirect("/cv", "cv_added")


@router.post("/cv/delete")
def delete_cv(request: Request, confirm: Annotated[str, Form()] = "") -> RedirectResponse:
    if confirm != "yes":
        raise ProfileNotFound("tick the box to confirm the deletion")
    cv_service.delete_cv_everywhere(app_settings(request), verify=True)
    return redirect("/cv", "cv_deleted")
