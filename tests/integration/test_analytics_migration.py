"""SPEC-004 FR-12: migrations 0004 and 0005 upgrade, back-fill and downgrade."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, insert, inspect, text

from odyssean.storage.migrate import MIGRATIONS_DIR, current_revision, upgrade_to_head
from odyssean.storage.tables import job, job_enrichment

NEW_TABLES = {"skill", "job_skill", "job_observation", "snapshot", "snapshot_metric", "company"}
VIEWS = {"v_job_full", "v_role_skill_salary"}
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    return db_engine


def _alembic(engine: Engine, action: str, revision: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        getattr(command, action)(config, revision)


def _job_row(job_id: str) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "source": "greenhouse",
        "source_job_id": job_id,
        "source_url": "https://example.invalid/job",
        "title": "ML Engineer",
        "company_name": "Acme",
        "company_norm": "acme",
        "location_raw": "London",
        "description_text": "text",
        "truncated": False,
        "description_hash": job_id,
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "dedup_cluster_id": job_id,
        "is_canonical": True,
        "pii_stripped": True,
        "schema_version": 1,
    }


def _enrichment_row(job_id: str, skills: Any) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "work_model": "hybrid",
        "salary_source": "none",
        "skills": skills,
        "is_agency": False,
        "enrichment_version": "rules-1",
        "provenance": {},
    }


def _views(engine: Engine) -> set[str]:
    return set(inspect(engine).get_view_names())


def test_upgrade_creates_tables_and_views_and_downgrade_removes_them(
    engine: Engine, tmp_path: Path
) -> None:
    """AC-13: upgrade, downgrade to 0003, upgrade again."""
    upgrade_to_head(engine, snapshot_dir=tmp_path)
    assert set(inspect(engine).get_table_names()) >= NEW_TABLES
    assert _views(engine) >= VIEWS
    _alembic(engine, "downgrade", "0003")
    assert not NEW_TABLES & set(inspect(engine).get_table_names())
    assert "run_source" not in inspect(engine).get_table_names()
    assert not VIEWS & _views(engine)
    assert current_revision(engine) == "0003"
    upgrade_to_head(engine, snapshot_dir=tmp_path)
    assert _views(engine) >= VIEWS


def test_downgrade_to_the_previous_revision_keeps_run_source(
    engine: Engine, tmp_path: Path
) -> None:
    upgrade_to_head(engine, snapshot_dir=tmp_path)
    _alembic(engine, "downgrade", "0004")
    tables = set(inspect(engine).get_table_names())
    assert "run_source" in tables
    assert not NEW_TABLES & tables


def test_upgrade_backfills_skills_from_existing_enrichment(engine: Engine) -> None:
    """AC-8: a database already holding enriched jobs gets skill and job_skill rows."""
    _alembic(engine, "upgrade", "0004")
    with engine.begin() as conn:
        for job_id, skills in {
            "j1": [
                {"label": "Python", "alias": "python", "esco_uri": None},
                {"label": "Python", "alias": "py", "esco_uri": None},
                {"label": "C++", "alias": "c++", "esco_uri": "http://example.invalid/cpp"},
            ],
            "j2": [{"label": "Python", "alias": "python", "esco_uri": None}],
            "j3": None,
            "j4": [{"alias": "no label"}, "not a dict"],
        }.items():
            conn.execute(insert(job).values(**_job_row(job_id)))
            conn.execute(insert(job_enrichment).values(**_enrichment_row(job_id, skills)))
    _alembic(engine, "upgrade", "head")
    with engine.connect() as conn:
        links = conn.execute(
            text(
                "SELECT job_id, skill_id, source, confidence, evidence FROM job_skill ORDER BY 1, 2"
            )
        ).all()
        skills = conn.execute(text("SELECT skill_id, name, esco_uri FROM skill ORDER BY 1")).all()
    assert [(r.job_id, r.skill_id) for r in links] == [
        ("j1", "c++"),
        ("j1", "python"),
        ("j2", "python"),
    ]
    assert {r.source for r in links} == {"backfill"}
    assert all(r.confidence is None for r in links)
    assert [(r.skill_id, r.name) for r in skills] == [("c++", "C++"), ("python", "Python")]
    assert {r.skill_id: r.esco_uri for r in skills}["c++"] == "http://example.invalid/cpp"


def test_backfill_handles_more_than_one_chunk(engine: Engine) -> None:
    _alembic(engine, "upgrade", "0004")
    count = 1_050  # more than one back-fill chunk
    with engine.begin() as conn:
        conn.execute(insert(job), [_job_row(f"j{i:05d}") for i in range(count)])
        conn.execute(
            insert(job_enrichment),
            [
                _enrichment_row(f"j{i:05d}", [{"label": "SQL", "alias": "sql", "esco_uri": None}])
                for i in range(count)
            ],
        )
    _alembic(engine, "upgrade", "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM job_skill")).scalar_one() == count
        assert conn.execute(text("SELECT COUNT(*) FROM skill")).scalar_one() == 1
