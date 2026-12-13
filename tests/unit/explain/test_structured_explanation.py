"""FR-23 (AC-23), C58: structured explanation from structured data, no LLM involved."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from odyssean.domain.job import Job, Seniority, Skill, WorkModel
from odyssean.explain.explanation import (
    Explanation,
    build_explanation,
    cv_spans_from_profile,
    find_span,
)
from odyssean.profile.models import (
    CandidateProfile,
    Preferences,
    ProfileSkill,
    ScoringSkill,
    ScoringView,
    SourceSpan,
)

NOW = datetime(2026, 12, 1, tzinfo=UTC)
ESCO = "http://data.europa.eu/esco/skill/"
PYTORCH, SQL, DOCKER, SPARK = (ESCO + x for x in ("pytorch", "sql", "docker", "spark"))
DESCRIPTION = "We use PyTorch daily. You will write SQL, ship with Docker and tune Spark jobs."


def make_job(**over: Any) -> Job:
    data: dict[str, Any] = {
        "job_id": "j1",
        "source": "fake",
        "source_job_id": "1",
        "source_url": "https://example.org/1",
        "title": "ML Engineer",
        "company_name": "Acme",
        "company_norm": "acme",
        "location_raw": "London, UK",
        "city": "London",
        "work_model": "hybrid",
        "employment_type": "full_time",
        "description_text": DESCRIPTION,
        "truncated": False,
        "description_hash": "h",
        "salary_source": "structured",
        "salary_annual_gbp_min": Decimal(60000),
        "salary_annual_gbp_max": Decimal(75000),
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "skills": [
            Skill(label="PyTorch", esco_uri=PYTORCH),
            Skill(label="SQL", esco_uri=SQL),
            Skill(label="Docker", esco_uri=DOCKER),
            Skill(label="Spark", esco_uri=SPARK),
        ],
        "dedup_cluster_id": "c1",
        "is_canonical": True,
        "enrichment_version": "rules-1",
        "provenance": {},
        "pii_stripped": True,
    }
    data.update(over)
    return Job(**data)


def make_view(labels: tuple[tuple[str, str | None], ...], **prefs: Any) -> ScoringView:
    return ScoringView(
        skills=[
            ScoringSkill(
                skill=Skill(label=label, esco_uri=uri),
                method="alias",
                confidence=1.0,
                strength="listed",
            )
            for label, uri in labels
        ],
        preferences=Preferences(**prefs),
    )


def _span(quote: str, start: int = 10) -> SourceSpan:
    return SourceSpan(start=start, end=start + len(quote), quote=quote)


def test_three_shared_skills_no_llm() -> None:
    """AC-23: three shared ESCO skills are listed with CV and posting spans, with alignment."""
    view = make_view(
        (("PyTorch", PYTORCH), ("SQL", SQL), ("Docker", DOCKER), ("Rust", ESCO + "rust")),
        locations=["London"],
        work_models=[WorkModel.HYBRID],
        seniority_min=Seniority.MID,
        seniority_max=Seniority.SENIOR,
        salary_floor_gbp=50000,
    )
    cv_spans = {PYTORCH: _span("PyTorch"), SQL: _span("SQL", 40), DOCKER: _span("Docker", 70)}
    explanation = build_explanation(
        view, make_job(), cv_spans=cv_spans, applied_filters=("location: London",)
    )
    assert [c.esco_uri for c in explanation.matched_skills] == [PYTORCH, SQL, DOCKER]
    first = explanation.matched_skills[0]
    assert first.cv_evidence == cv_spans[PYTORCH]
    assert first.job_evidence is not None
    assert DESCRIPTION[first.job_evidence.start : first.job_evidence.end] == "PyTorch"
    assert first.job_evidence.quote == "PyTorch"
    assert {a.dimension: a.status for a in explanation.alignment} == {
        "seniority": "aligned",
        "location": "aligned",
        "work_model": "aligned",
        "salary": "aligned",
    }
    assert explanation.applied_filters == ["location: London"]
    assert Explanation.model_validate_json(explanation.model_dump_json()) == explanation


def test_deterministic_and_unmatched_skills_are_left_out() -> None:
    view = make_view((("Rust", ESCO + "rust"),))
    first = build_explanation(view, make_job())
    assert first.matched_skills == []
    assert first == build_explanation(view, make_job())


def test_misalignment_and_unknowns_are_stated_not_hidden() -> None:
    view = make_view(
        (),
        locations=["Manchester"],
        work_models=[WorkModel.ONSITE],
        seniority_min=Seniority.LEAD_PLUS,
        salary_floor_gbp=90000,
    )
    job = make_job()
    status = {a.dimension: a.status for a in build_explanation(view, job).alignment}
    assert status == {
        "seniority": "not_aligned",
        "location": "not_aligned",
        "work_model": "not_aligned",
        "salary": "not_aligned",
    }
    unknown = make_job(
        seniority=Seniority.UNKNOWN,
        work_model=WorkModel.UNKNOWN,
        salary_annual_gbp_min=None,
        salary_annual_gbp_max=None,
    )
    status = {a.dimension: a.status for a in build_explanation(view, unknown).alignment}
    assert status["seniority"] == status["work_model"] == status["salary"] == "unknown"


def test_no_preferences_means_unknown_and_remote_jobs_match_any_location() -> None:
    plain = {a.dimension: a.status for a in build_explanation(make_view(()), make_job()).alignment}
    assert set(plain.values()) == {"unknown"}
    view = make_view((), locations=["Leeds"])
    remote = make_job(work_model=WorkModel.REMOTE, city=None, location_raw="Remote UK")
    location = next(
        a for a in build_explanation(view, remote).alignment if a.dimension == "location"
    )
    assert location.status == "aligned"


def test_find_span_whole_word_and_case_insensitive() -> None:
    text = "Experience with R and Rust; also r-based tools"
    span = find_span(text, "R")
    assert span is not None
    assert text[span.start : span.end] == "R"
    assert find_span(text, "Go") is None
    assert find_span("C++ and C#", "C++") is not None


def test_cv_spans_come_from_profile_evidence() -> None:
    profile = CandidateProfile(
        profile_id="p1",
        parse_method="rules",
        source_file_hash="a" * 64,
        skills=[
            ProfileSkill(
                skill=Skill(label="PyTorch", esco_uri=PYTORCH),
                method="alias",
                confidence=1.0,
                evidence=[_span("PyTorch", 5), _span("PyTorch", 90)],
                strength="evidenced",
                provenance="parsed",
            ),
            ProfileSkill(
                skill=Skill(label="Rust"),
                method="user",
                confidence=1.0,
                evidence=[],
                strength="listed",
                provenance="user_asserted",
            ),
        ],
    )
    assert cv_spans_from_profile(profile) == {PYTORCH: _span("PyTorch", 5)}
