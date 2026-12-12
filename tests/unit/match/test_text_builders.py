"""FR-17, FR-18: deterministic job and CV text, content hashes, deterministic truncation."""

from datetime import UTC, datetime
from typing import Any

from odyssean.domain.job import Job, Skill
from odyssean.match.text import (
    MAX_CV_CHARS,
    MAX_EXCERPT_CHARS,
    THIN_POSTING_CHARS,
    cv_text,
    job_text,
    truncate_words,
)
from odyssean.profile.models import (
    Preferences,
    RedactedEducation,
    RedactedRole,
    ScoringSkill,
    ScoringView,
)

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _job(**over: Any) -> Job:
    data: dict[str, Any] = {
        "job_id": "j1",
        "source": "fake",
        "source_job_id": "1",
        "source_url": "https://example.org/1",
        "title": "ML Engineer",
        "company_name": "Acme",
        "company_norm": "acme",
        "location_raw": "London",
        "work_model": "hybrid",
        "employment_type": "full_time",
        "description_text": "Build and serve models. " * 20,
        "truncated": False,
        "description_hash": "h",
        "salary_source": "none",
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "skills": [Skill(label="PyTorch"), Skill(label="MLOps")],
        "dedup_cluster_id": "c1",
        "is_canonical": True,
        "enrichment_version": "rules-1",
        "provenance": {},
        "pii_stripped": True,
    }
    data.update(over)
    return Job(**data)


def _view(**over: Any) -> ScoringView:
    data: dict[str, Any] = {
        "summary": "ML engineer with five years of experience.",
        "roles": [
            RedactedRole(
                employer="Acme", title="ML Engineer", start="2021-01", description="Served models."
            )
        ],
        "skills": [
            ScoringSkill(
                skill=Skill(label="PyTorch"), method="alias", confidence=1.0, strength="listed"
            )
        ],
        "education": [RedactedEducation(institution="Test University", degree="MSc")],
    }
    data.update(over)
    return ScoringView(**data)


def test_job_text_has_title_skills_and_excerpt() -> None:
    built = job_text(_job())
    assert built.text.startswith("ML Engineer")
    assert "PyTorch, MLOps" in built.text
    assert "Build and serve models." in built.text
    assert built.thin_posting is False


def test_job_text_excerpt_is_capped() -> None:
    built = job_text(_job(description_text="word " * 5000))
    assert len(built.text) <= MAX_EXCERPT_CHARS + 200


def test_thin_posting_flag() -> None:
    built = job_text(_job(description_text="Short ad."))
    assert built.thin_posting is True
    assert len("Short ad.") < THIN_POSTING_CHARS


def test_hash_changes_with_content() -> None:
    """Embedding cache key: a changed posting gives a changed hash, same content the same."""
    a = job_text(_job())
    assert a.content_hash == job_text(_job()).content_hash
    assert a.content_hash != job_text(_job(title="Data Scientist")).content_hash
    assert cv_text(_view()).content_hash != cv_text(_view(summary="Other.")).content_hash


def test_job_text_ignores_company_and_location() -> None:
    assert job_text(_job(company_name="Zed", location_raw="Leeds")) == job_text(_job())


def test_truncate_words_is_deterministic_and_on_word_boundary() -> None:
    text = "alpha beta gamma delta"
    assert truncate_words(text, 12) == "alpha beta"
    assert truncate_words(text, 12) == truncate_words(text, 12)
    assert truncate_words(text, 100) == text
    assert truncate_words("x" * 50, 10) == "x" * 10


def test_truncate_collapses_whitespace() -> None:
    assert truncate_words("a \n\n  b\tc", 50) == "a b c"


def test_cv_text_content_and_no_preferences() -> None:
    view = _view(preferences=Preferences(locations=["Secretville"], salary_floor_gbp=99999))
    built = cv_text(view)
    for part in ("five years", "ML Engineer", "Acme", "PyTorch", "Test University", "MSc"):
        assert part in built.text
    assert "Secretville" not in built.text
    assert "99999" not in built.text


def test_cv_text_is_capped() -> None:
    roles = [
        RedactedRole(employer="E", title="T", start="2020-01", description="word " * 400)
        for _ in range(20)
    ]
    assert len(cv_text(_view(roles=roles)).text) <= MAX_CV_CHARS


def test_cv_text_empty_view() -> None:
    built = cv_text(ScoringView())
    assert built.text == ""
    assert len(built.content_hash) == 64
