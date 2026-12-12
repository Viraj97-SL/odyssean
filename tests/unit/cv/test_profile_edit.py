"""FR-6, FR-5 (AC-6), C29: the profile store keeps user edits and asks before a re-parse
replaces them; `user_facts` are written only through their own call and survive a re-parse."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine

from odyssean.config.settings import Settings
from odyssean.cv.profile_store import (
    add_education,
    add_role,
    add_skill,
    edit_role,
    has_user_edits,
    load_profile,
    profile_hash,
    remove_education,
    remove_role,
    remove_skill,
    save_parsed_profile,
    set_preferences,
    set_user_facts,
)
from odyssean.domain.errors import ProfileEditConflict, ProfileNotFound
from odyssean.domain.job import Skill, WorkModel
from odyssean.profile.models import (
    CandidateProfile,
    Education,
    Preferences,
    ProfileSkill,
    Role,
    UserFacts,
)
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store

CV_ID = "cv_0123456789abcdef"
FILE_HASH = "a" * 64


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    eng = ensure_cv_store(settings)
    migrate_cv_store(eng, settings)
    with eng.begin() as conn:
        from datetime import UTC, datetime

        from sqlalchemy import insert

        from odyssean.storage.cv_tables import cv_file

        conn.execute(
            insert(cv_file).values(
                cv_id=CV_ID,
                content_hash=FILE_HASH,
                extension=".pdf",
                size_bytes=1,
                page_count=1,
                stored_path="x",
                created_at=datetime.now(UTC),
            )
        )
    yield eng
    eng.dispose()


def parsed_skill(label: str) -> ProfileSkill:
    return ProfileSkill(
        skill=Skill(label=label),
        method="alias",
        confidence=1.0,
        strength="listed",
        provenance="parsed",
    )


def parsed_profile(labels: tuple[str, ...] = ("Python", "SQL")) -> CandidateProfile:
    return CandidateProfile(
        profile_id=CV_ID,
        parse_method="pdfplumber",
        source_file_hash=FILE_HASH,
        summary="Synthetic summary.",
        roles=[
            Role(
                employer="Northwind Traders Ltd",
                title="ML Engineer",
                start="2021-03",
                provenance="parsed",
            )
        ],
        skills=[parsed_skill(label) for label in labels],
    )


def test_save_and_load_round_trip(engine: Engine) -> None:
    saved = save_parsed_profile(engine, CV_ID, parsed_profile())
    assert load_profile(engine, CV_ID) == saved
    assert load_profile(engine, "cv_missing") is None
    assert not has_user_edits(saved)


def test_edits_are_tagged_and_removal_is_recorded(engine: Engine) -> None:
    """AC-6: removing a skill and adding one yields user_edited and user_asserted markers."""
    save_parsed_profile(engine, CV_ID, parsed_profile())
    remove_skill(engine, CV_ID, "sql")
    edited = add_skill(engine, CV_ID, "PyTorch")

    labels = [s.skill.label for s in edited.skills]
    assert "SQL" not in labels
    added = next(s for s in edited.skills if s.skill.label == "PyTorch")
    assert added.provenance == "user_asserted"
    assert added.method == "user"
    assert edited.user_removed == ["skill:sql"]
    assert has_user_edits(edited)
    assert load_profile(engine, CV_ID) == edited


def test_role_and_education_edits(engine: Engine) -> None:
    save_parsed_profile(engine, CV_ID, parsed_profile())
    role = Role(
        employer="Fictional Labs", title="Data Scientist", start="2019-01", provenance="parsed"
    )
    with_role = add_role(engine, CV_ID, role)
    assert with_role.roles[-1].provenance == "user_asserted"

    changed = edit_role(engine, CV_ID, 0, with_role.roles[0].model_copy(update={"title": "Lead"}))
    assert changed.roles[0].title == "Lead"
    assert changed.roles[0].provenance == "user_edited"

    school = Education(institution="Specimen University", provenance="parsed")
    assert add_education(engine, CV_ID, school).education[0].provenance == "user_asserted"
    assert remove_education(engine, CV_ID, 0).user_removed == []  # a user-made item leaves no mark


def test_removing_a_parsed_item_is_recorded(engine: Engine) -> None:
    """A parsed role or education removed by the user is remembered, so a re-parse asks."""
    base = parsed_profile().model_copy(
        update={"education": [Education(institution="Specimen University", provenance="parsed")]}
    )
    save_parsed_profile(engine, CV_ID, base)
    after_edu = remove_education(engine, CV_ID, 0)
    assert after_edu.user_removed == ["education:specimen university"]
    after_role = remove_role(engine, CV_ID, 0)
    assert after_role.user_removed[-1] == "role:northwind traders ltd|ml engineer"
    assert has_user_edits(after_role)


def test_reparse_requires_confirmation(engine: Engine) -> None:
    """AC-6: re-parsing the same file raises until confirmed, and the edits survive the refusal."""
    save_parsed_profile(engine, CV_ID, parsed_profile())
    edited = add_skill(engine, CV_ID, "PyTorch")

    with pytest.raises(ProfileEditConflict):
        save_parsed_profile(engine, CV_ID, parsed_profile())
    assert load_profile(engine, CV_ID) == edited

    replaced = save_parsed_profile(engine, CV_ID, parsed_profile(("Rust",)), confirm_overwrite=True)
    assert [s.skill.label for s in replaced.skills] == ["Rust"]
    assert not has_user_edits(replaced)


def test_reparse_without_edits_needs_no_confirmation(engine: Engine) -> None:
    save_parsed_profile(engine, CV_ID, parsed_profile())
    again = save_parsed_profile(engine, CV_ID, parsed_profile(("Rust",)))
    assert [s.skill.label for s in again.skills] == ["Rust"]


def test_user_facts_and_preferences_are_separate_and_survive_reparse(engine: Engine) -> None:
    """FR-5: user_facts are written only by their own call and are not a parse output."""
    save_parsed_profile(engine, CV_ID, parsed_profile())
    set_user_facts(engine, CV_ID, UserFacts(right_to_work="yes"))
    set_preferences(engine, CV_ID, Preferences(work_models=[WorkModel.REMOTE]))
    assert not has_user_edits(load_profile(engine, CV_ID))  # type: ignore[arg-type]

    again = save_parsed_profile(engine, CV_ID, parsed_profile(("Rust",)))
    assert again.user_facts.right_to_work == "yes"
    assert again.preferences.work_models == [WorkModel.REMOTE]

    incoming = parsed_profile().model_copy(
        update={"user_facts": UserFacts(notice_period="1 month")}
    )
    kept = save_parsed_profile(engine, CV_ID, incoming)
    assert kept.user_facts.notice_period is None  # a parser cannot write user_facts
    assert kept.user_facts.right_to_work == "yes"


def test_unknown_cv_and_missing_items_are_typed_errors(engine: Engine) -> None:
    with pytest.raises(ProfileNotFound):
        add_skill(engine, "cv_missing", "Python")
    save_parsed_profile(engine, CV_ID, parsed_profile())
    with pytest.raises(ProfileNotFound):
        remove_skill(engine, CV_ID, "Fortran")
    with pytest.raises(ProfileNotFound):
        remove_role(engine, CV_ID, 9)


def test_profile_hash_is_stable_and_changes_with_content() -> None:
    first = parsed_profile()
    assert profile_hash(first) == profile_hash(parsed_profile())
    assert profile_hash(first) != profile_hash(parsed_profile(("Rust",)))
