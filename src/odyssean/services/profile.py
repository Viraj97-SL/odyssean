"""Profile actions: skills and preferences (FR-6, C69). User input only; nothing is scored here."""

from __future__ import annotations

from odyssean.config.settings import Settings
from odyssean.cv.profile_store import add_skill, load_profile, remove_skill, set_preferences
from odyssean.domain.errors import ProfileNotFound
from odyssean.domain.job import Seniority, WorkModel
from odyssean.profile.models import CandidateProfile, Preferences, ProfileSkill
from odyssean.services.store import cv_engine, resolve_cv_id


def list_skills(settings: Settings, cv_id: str | None = None) -> list[ProfileSkill]:
    with cv_engine(settings) as engine:
        stored = load_profile(engine, resolve_cv_id(engine, cv_id))
    if stored is None:
        raise ProfileNotFound("no profile is stored for this CV")
    return list(stored.skills)


def add_user_skill(settings: Settings, label: str, cv_id: str | None = None) -> CandidateProfile:
    with cv_engine(settings) as engine:
        return add_skill(engine, resolve_cv_id(engine, cv_id), label)


def remove_user_skill(settings: Settings, label: str, cv_id: str | None = None) -> CandidateProfile:
    with cv_engine(settings) as engine:
        return remove_skill(engine, resolve_cv_id(engine, cv_id), label)


def update_preferences(
    settings: Settings,
    cv_id: str | None = None,
    *,
    locations: list[str] | None = None,
    work_models: list[WorkModel] | None = None,
    salary_floor_gbp: int | None = None,
    seniority_min: Seniority | None = None,
    seniority_max: Seniority | None = None,
    needs_sponsorship: bool | None = None,
) -> Preferences:
    """Change only the preferences that are given; the rest keep their stored value."""
    given = {
        "locations": locations,
        "work_models": work_models,
        "salary_floor_gbp": salary_floor_gbp,
        "seniority_min": seniority_min,
        "seniority_max": seniority_max,
        "needs_sponsorship": needs_sponsorship,
    }
    changes = {key: value for key, value in given.items() if value is not None}
    with cv_engine(settings) as engine:
        resolved = resolve_cv_id(engine, cv_id)
        stored = load_profile(engine, resolved)
        if stored is None:
            raise ProfileNotFound("no profile is stored for this CV")
        merged = Preferences.model_validate({**stored.preferences.model_dump(), **changes})
        return set_preferences(engine, resolved, merged).preferences
