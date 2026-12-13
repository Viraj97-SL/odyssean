"""Profile repository and user edits (FR-6, FR-5, C29).

With `ingest` this is one of the two writers of the CV store (C03 allowlist). A parse is saved
with `save_parsed_profile`; if the stored profile carries user edits (a non-`parsed` provenance
or a recorded removal) the save raises `ProfileEditConflict` unless `confirm_overwrite` is true.
`user_facts` and `preferences` are user input, not parse output: a parse never writes them, and a
re-parse keeps them. Edits are tagged `user_asserted` (added) or `user_edited` (changed) and
removals are recorded in `user_removed`. Profiles are immutable models; every edit builds a new
one and writes it in one transaction.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Connection, Engine, insert, select, update

from odyssean.cv.skill_map import map_cv_skills
from odyssean.domain.errors import ProfileEditConflict, ProfileNotFound
from odyssean.profile.models import (
    SCHEMA_VERSION,
    CandidateProfile,
    Education,
    Preferences,
    ProfileSkill,
    Role,
    UserFacts,
)
from odyssean.storage.cv_tables import profile as profile_table

Change = Callable[[CandidateProfile], CandidateProfile]


def profile_hash(profile: CandidateProfile) -> str:
    """SHA-256 of the canonical JSON; recorded in match manifests (no CV text leaves with it)."""
    return hashlib.sha256(profile.model_dump_json().encode("utf-8")).hexdigest()


def has_user_edits(profile: CandidateProfile) -> bool:
    """True if any item is user-made or a parsed item was removed (preferences and user_facts
    are user input by nature and do not count)."""
    provenances = (
        [r.provenance for r in profile.roles]
        + [e.provenance for e in profile.education]
        + [s.provenance for s in profile.skills]
        + [p.provenance for p in profile.projects]
    )
    return bool(profile.user_removed) or any(value != "parsed" for value in provenances)


def _norm(value: str) -> str:
    return " ".join(value.casefold().split())


def _read(conn: Connection, cv_id: str) -> CandidateProfile | None:
    row = conn.execute(select(profile_table.c.data).where(profile_table.c.cv_id == cv_id)).first()
    return None if row is None else CandidateProfile.model_validate(row.data)


def _write(conn: Connection, cv_id: str, value: CandidateProfile, *, exists: bool) -> None:
    values = {
        "schema_version": SCHEMA_VERSION,
        "profile_hash": profile_hash(value),
        "data": value.model_dump(mode="json"),
        "updated_at": datetime.now(UTC),
    }
    if exists:
        conn.execute(update(profile_table).where(profile_table.c.cv_id == cv_id).values(**values))
    else:
        conn.execute(insert(profile_table).values(cv_id=cv_id, **values))


def load_profile(engine: Engine, cv_id: str) -> CandidateProfile | None:
    with engine.connect() as conn:
        return _read(conn, cv_id)


def save_parsed_profile(
    engine: Engine, cv_id: str, parsed: CandidateProfile, *, confirm_overwrite: bool = False
) -> CandidateProfile:
    """Store a fresh parse. Existing user_facts and preferences are kept (a parse cannot write
    them); existing user edits are replaced only with `confirm_overwrite`."""
    with engine.begin() as conn:
        current = _read(conn, cv_id)
        if current is not None and has_user_edits(current) and not confirm_overwrite:
            raise ProfileEditConflict("re-parsing would replace your edits; confirm to continue")
        keep = current or parsed.model_copy(
            update={"user_facts": UserFacts(), "preferences": Preferences()}
        )
        stored = parsed.model_copy(
            update={
                "user_facts": keep.user_facts,
                "preferences": keep.preferences,
                "user_removed": [],
            }
        )
        _write(conn, cv_id, stored, exists=current is not None)
    return stored


def _edit(engine: Engine, cv_id: str, change: Change) -> CandidateProfile:
    with engine.begin() as conn:
        current = _read(conn, cv_id)
        if current is None:
            raise ProfileNotFound("no profile is stored for this CV")
        changed = change(current)
        _write(conn, cv_id, changed, exists=True)
    return changed


def _check_index(items: list[object], index: int) -> None:
    if not 0 <= index < len(items):
        raise ProfileNotFound("there is no such item in the profile")


def add_skill(engine: Engine, cv_id: str, label: str) -> CandidateProfile:
    """Add a skill the user asserts; it goes through the same mapper as parsed skills."""

    def change(p: CandidateProfile) -> CandidateProfile:
        known = {_norm(s.skill.label) for s in p.skills}
        fresh = [
            s.model_copy(update={"confidence": 1.0})
            for s in map_cv_skills([label], provenance="user_asserted", method_override="user")
            if _norm(s.skill.label) not in known
        ]
        gone = {f"skill:{_norm(s.skill.label)}" for s in fresh}
        removed = [key for key in p.user_removed if key not in gone]
        return p.model_copy(update={"skills": [*p.skills, *fresh], "user_removed": removed})

    return _edit(engine, cv_id, change)


def remove_skill(engine: Engine, cv_id: str, label: str) -> CandidateProfile:
    def change(p: CandidateProfile) -> CandidateProfile:
        match = [s for s in p.skills if _norm(s.skill.label) == _norm(label)]
        if not match:
            raise ProfileNotFound("the profile has no such skill")
        kept: list[ProfileSkill] = [s for s in p.skills if s not in match]
        keys = [f"skill:{_norm(s.skill.label)}" for s in match if s.provenance == "parsed"]
        return p.model_copy(update={"skills": kept, "user_removed": [*p.user_removed, *keys]})

    return _edit(engine, cv_id, change)


def _role_key(role: Role) -> str:
    return f"role:{_norm(role.employer)}|{_norm(role.title)}"


def add_role(engine: Engine, cv_id: str, role: Role) -> CandidateProfile:
    made = role.model_copy(update={"provenance": "user_asserted", "spans": []})
    return _edit(engine, cv_id, lambda p: p.model_copy(update={"roles": [*p.roles, made]}))


def edit_role(engine: Engine, cv_id: str, index: int, role: Role) -> CandidateProfile:
    def change(p: CandidateProfile) -> CandidateProfile:
        _check_index(list(p.roles), index)
        roles = list(p.roles)
        roles[index] = role.model_copy(update={"provenance": "user_edited"})
        return p.model_copy(update={"roles": roles})

    return _edit(engine, cv_id, change)


def remove_role(engine: Engine, cv_id: str, index: int) -> CandidateProfile:
    def change(p: CandidateProfile) -> CandidateProfile:
        _check_index(list(p.roles), index)
        gone = p.roles[index]
        marks = [_role_key(gone)] if gone.provenance == "parsed" else []
        roles = [r for i, r in enumerate(p.roles) if i != index]
        return p.model_copy(update={"roles": roles, "user_removed": [*p.user_removed, *marks]})

    return _edit(engine, cv_id, change)


def add_education(engine: Engine, cv_id: str, education: Education) -> CandidateProfile:
    made = education.model_copy(update={"provenance": "user_asserted", "spans": []})
    return _edit(engine, cv_id, lambda p: p.model_copy(update={"education": [*p.education, made]}))


def remove_education(engine: Engine, cv_id: str, index: int) -> CandidateProfile:
    def change(p: CandidateProfile) -> CandidateProfile:
        _check_index(list(p.education), index)
        gone = p.education[index]
        marks = [f"education:{_norm(gone.institution)}"] if gone.provenance == "parsed" else []
        kept = [e for i, e in enumerate(p.education) if i != index]
        return p.model_copy(update={"education": kept, "user_removed": [*p.user_removed, *marks]})

    return _edit(engine, cv_id, change)


def set_preferences(engine: Engine, cv_id: str, preferences: Preferences) -> CandidateProfile:
    return _edit(engine, cv_id, lambda p: p.model_copy(update={"preferences": preferences}))


def set_user_facts(engine: Engine, cv_id: str, facts: UserFacts) -> CandidateProfile:
    """The only writer of `user_facts`: never scored, never in a prompt (FR-5)."""
    return _edit(engine, cv_id, lambda p: p.model_copy(update={"user_facts": facts}))
