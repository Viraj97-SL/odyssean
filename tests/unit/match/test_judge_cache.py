"""NFR-5, FR-7, C55 follow-up: the judge cache is persisted in the CV store by content hash.

A fresh `LLMJudge` over a fresh store connection stands in for another process: it must find
the scores a first judge wrote and make no provider call. Deleting the CV removes the cache.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, insert

from llm_stubs import StubProvider, cv_store, gated_client
from odyssean.config.settings import Settings
from odyssean.cv.delete import delete_cv, verify_cv_deleted
from odyssean.domain.job import Job, Skill
from odyssean.match.judge import LLMJudge
from odyssean.match.judge_cache import PersistentJudgeCache
from odyssean.profile.models import ScoringSkill, ScoringView
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import cv_file

NOW = datetime(2026, 12, 13, tzinfo=UTC)
CV = "cv_cache"
OTHER = "cv_other"
VIEW = ScoringView(
    summary="Machine learning engineer",
    skills=[
        ScoringSkill(
            skill=Skill(label="Python", esco_uri="http://data.europa.eu/esco/skill/python"),
            method="alias",
            confidence=1.0,
            strength="listed",
        )
    ],
)


def _job(job_id: str) -> Job:
    return Job(
        job_id=job_id,
        source="fake",
        source_job_id=job_id,
        source_url=f"https://example.org/{job_id}",
        title=f"Engineer {job_id}",
        company_name="Acme",
        company_norm="acme",
        location_raw="London",
        work_model="hybrid",
        employment_type="full_time",
        description_text="Build ranking models in Python.",
        truncated=False,
        description_hash="h" + job_id,
        salary_source="none",
        first_seen_at=NOW,
        last_seen_at=NOW,
        role_family="ml_engineer",
        seniority="mid",
        skills=[],
        dedup_cluster_id=job_id,
        is_canonical=True,
        enrichment_version="rules-1",
        provenance={},
        pii_stripped=True,
        schema_version=1,
    )


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    with cv_store(tmp_path) as built:
        with built.begin() as conn:
            for cv_id in (CV, OTHER):
                conn.execute(
                    insert(cv_file).values(
                        cv_id=cv_id,
                        content_hash=f"hash-{cv_id}",
                        extension=".pdf",
                        size_bytes=1,
                        stored_path=str(tmp_path / cv_id),
                        created_at=NOW,
                    )
                )
        yield built


def _judge(engine: Engine, provider: StubProvider, cv_id: str = CV) -> LLMJudge:
    return LLMJudge(gated_client(engine, provider), PersistentJudgeCache(engine, cv_id))


def test_cache_round_trips_by_key(engine: Engine) -> None:
    cache = PersistentJudgeCache(engine, CV)
    assert "k" not in cache
    cache["k"] = 0.25
    assert "k" in cache
    assert cache["k"] == 0.25
    assert PersistentJudgeCache(engine, CV)["k"] == 0.25
    assert "k" not in PersistentJudgeCache(engine, OTHER)


def test_missing_key_raises(engine: Engine) -> None:
    with pytest.raises(KeyError):
        PersistentJudgeCache(engine, CV)["absent"]


def test_second_judge_is_free(engine: Engine) -> None:
    """NFR-5: a second process (new judge, new cache object) makes no provider call."""
    first_provider = StubProvider(lambda _p: '{"score": 0.6}')
    first = _judge(engine, first_provider).judge(VIEW, [_job("a")])
    second_provider = StubProvider(lambda _p: '{"score": 0.1}')
    second = _judge(engine, second_provider).judge(VIEW, [_job("a")])
    assert first.scores == second.scores == {"a": 0.6}
    assert (first.calls, second.calls) == (1, 0)
    assert second_provider.received == []


def test_survives_reopening_the_store(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    with engine.begin() as conn:
        conn.execute(
            insert(cv_file).values(
                cv_id=CV, content_hash="h", extension=".pdf", size_bytes=1,
                stored_path="x", created_at=NOW,
            )
        )  # fmt: skip
    PersistentJudgeCache(engine, CV)["k"] = 0.5
    engine.dispose()
    reopened = ensure_cv_store(settings)
    try:
        assert PersistentJudgeCache(reopened, CV)["k"] == 0.5
    finally:
        reopened.dispose()


def test_delete_cv_removes_only_its_cache(engine: Engine, tmp_path: Path) -> None:
    """FR-7: delete and verify cover the cache; another CV's cache stays."""
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    PersistentJudgeCache(engine, CV)["k"] = 0.5
    PersistentJudgeCache(engine, OTHER)["k"] = 0.7
    assert "row in judge_cache" in verify_cv_deleted(engine, settings, CV)
    delete_cv(engine, settings, CV)
    assert verify_cv_deleted(engine, settings, CV) == []
    assert "k" not in PersistentJudgeCache(engine, CV)
    assert PersistentJudgeCache(engine, OTHER)["k"] == 0.7
