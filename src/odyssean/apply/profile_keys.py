"""Flatten a SPEC-002 `CandidateProfile` into the key vocabulary the apply mapper fills from.

The mapper (A28 to A31) picks a profile key for each form field; this module is the one place that
turns the profile into `key -> value`. It carries only what the profile really holds: identity,
roles (most recent first), education and the user-entered facts. Keys the profile has no source for
(city, country, GitHub and portfolio URLs, years of experience, availability, highest education
level, field of study) are simply absent, so their fields stay `needs_user` rather than guessed.
Months stay as `YYYY-MM`; the fill step formats a date for the control it meets.
"""

from __future__ import annotations

from odyssean.profile.models import CandidateProfile, UserFacts

# Apply key -> `UserFacts` field. These come only from what the user entered (FR-18).
USER_FACT_KEYS: dict[str, str] = {
    "notice_period": "notice_period",
    "salary_expectation": "salary_expectation",
    "right_to_work_uk": "right_to_work",
    "requires_sponsorship": "sponsorship",
}


def _put(out: dict[str, str], key: str, value: str | int | None) -> None:
    if value is not None and str(value).strip():
        out[key] = str(value).strip()


def _identity_keys(profile: CandidateProfile) -> dict[str, str]:
    out: dict[str, str] = {}
    identity = profile.identity
    _put(out, "full_name", identity.name)
    if identity.name:
        first, _, last = identity.name.strip().partition(" ")
        _put(out, "first_name", first)
        _put(out, "last_name", last)
    _put(out, "email", identity.email)
    _put(out, "phone", identity.phone)
    _put(out, "linkedin_url", identity.linkedin)
    return out


def _history_keys(profile: CandidateProfile) -> dict[str, str]:
    out: dict[str, str] = {}
    roles = sorted(profile.roles, key=lambda r: r.start, reverse=True)
    for i, role in enumerate(roles):
        _put(out, f"work_history.{i}.employer", role.employer)
        _put(out, f"work_history.{i}.title", role.title)
        _put(out, f"work_history.{i}.start_date", role.start)
        _put(out, f"work_history.{i}.end_date", role.end)
        _put(out, f"work_history.{i}.summary", role.description)
    if roles:
        _put(out, "current_employer", roles[0].employer)
        _put(out, "current_title", roles[0].title)
    for i, education in enumerate(profile.education):
        _put(out, f"education.{i}.institution", education.institution)
        _put(out, f"education.{i}.degree", education.degree)
        _put(out, f"education.{i}.end_year", education.end_year)
    return out


def _fact_keys(facts: UserFacts) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, fact_field in USER_FACT_KEYS.items():
        _put(out, key, getattr(facts, fact_field))
    return out


def flatten_profile(profile: CandidateProfile) -> dict[str, str]:
    """The apply key -> value view of `profile`; only keys with a real source are present."""
    return {**_identity_keys(profile), **_history_keys(profile), **_fact_keys(profile.user_facts)}
