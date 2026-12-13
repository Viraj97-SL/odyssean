"""Profile page: review, remove and add skills, remove roles and education, preferences (FR-6)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from odyssean.domain.errors import ConfigurationError
from odyssean.domain.job import Seniority, WorkModel
from odyssean.services import cv as cv_service
from odyssean.services import profile as profile_service
from odyssean.ui.routes.common import app_settings, redirect, render

router = APIRouter()
PROFILE: str = "/profile"


def _opt_int(raw: str, name: str) -> int | None:
    text = raw.strip()
    if not text:
        return None
    if not text.isdigit():
        raise ConfigurationError(f"{name} must be a whole number")
    return int(text)


def _opt_enum[E: (Seniority, WorkModel)](kind: type[E], raw: str, name: str) -> E | None:
    if not raw:
        return None
    try:
        return kind(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} is not a valid choice") from exc


@router.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request) -> HTMLResponse:
    _, stored = cv_service.show_profile(app_settings(request))
    return render(
        request,
        "profile.html",
        active="profile",
        profile=stored,
        prefs=stored.preferences,
        work_models=[m for m in WorkModel if m is not WorkModel.UNKNOWN],
        seniorities=[s for s in Seniority if s is not Seniority.UNKNOWN],
    )


@router.post("/profile/skills/add")
def add_skill(request: Request, label: Annotated[str, Form()]) -> RedirectResponse:
    profile_service.add_user_skill(app_settings(request), label.strip())
    return redirect(PROFILE, "skill_added")


@router.post("/profile/skills/remove")
def remove_skill(request: Request, label: Annotated[str, Form()]) -> RedirectResponse:
    profile_service.remove_user_skill(app_settings(request), label)
    return redirect(PROFILE, "skill_removed")


@router.post("/profile/roles/remove")
def remove_role(request: Request, index: Annotated[int, Form(ge=0)]) -> RedirectResponse:
    cv_service.edit_profile(app_settings(request), remove_role_index=index)
    return redirect(PROFILE, "role_removed")


@router.post("/profile/education/remove")
def remove_education(request: Request, index: Annotated[int, Form(ge=0)]) -> RedirectResponse:
    cv_service.edit_profile(app_settings(request), remove_education_index=index)
    return redirect(PROFILE, "education_removed")


@router.post("/profile/prefs")
def set_preferences(
    request: Request,
    locations: Annotated[str, Form()] = "",
    work_models: Annotated[list[str] | None, Form()] = None,
    salary_floor: Annotated[str, Form()] = "",
    seniority_min: Annotated[str, Form()] = "",
    seniority_max: Annotated[str, Form()] = "",
    needs_sponsorship: Annotated[str, Form()] = "",
) -> RedirectResponse:
    models = [_opt_enum(WorkModel, m, "work model") for m in work_models or []]
    profile_service.update_preferences(
        app_settings(request),
        locations=[p.strip() for p in locations.split(",") if p.strip()],
        work_models=[m for m in models if m is not None],
        salary_floor_gbp=_opt_int(salary_floor, "salary floor"),
        seniority_min=_opt_enum(Seniority, seniority_min, "seniority"),
        seniority_max=_opt_enum(Seniority, seniority_max, "seniority"),
        needs_sponsorship={"yes": True, "no": False}.get(needs_sponsorship),
    )
    return redirect(PROFILE, "prefs_saved")
