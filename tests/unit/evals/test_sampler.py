"""SPEC-005 FR-1 (AC-1): the seeded, stratified sampler core and the read-only local reader."""

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, insert, text
from sqlalchemy.exc import OperationalError

from odyssean.config.settings import Settings
from odyssean.domain.policy import Publication
from odyssean.evals.sampling.reader import (
    SamplingRefusedError,
    open_local_readonly,
    read_candidates,
    read_open_jobs,
    read_pair_rows,
)
from odyssean.evals.sampling.sample import Candidate, corpus_id, draw_postings
from odyssean.storage.tables import job, job_enrichment, metadata

FAMILIES = ("ml_engineer", "data_scientist", "analyst", "other")
SENIORITIES = ("junior", "mid", "senior", "unknown")


def _pool() -> list[Candidate]:
    """Synthetic candidates: a big source, a small one, and one rare role family."""
    rows: list[Candidate] = []
    for index in range(300):
        family = "ml_engineer" if index % 3 else "data_scientist"
        rows.append(Candidate(f"big-{index:03d}", "src_big", family, SENIORITIES[index % 4], "h"))
    for index in range(60):
        rows.append(Candidate(f"small-{index:03d}", "src_small", "analyst", "mid", "h"))
    rows += [Candidate(f"rare-{i}", "src_big", "other", "unknown", "h") for i in range(4)]
    return rows


def test_seeded_stratified_floor_and_corpus_id() -> None:
    """FR-1: same seed gives the same sample; floors, sources and corpus id hold."""
    pool = _pool()
    first = draw_postings(pool, size=60, seed=7)
    again = draw_postings(list(reversed(pool)), size=60, seed=7)
    other = draw_postings(pool, size=60, seed=8)
    assert [c.job_id for c in first] == [c.job_id for c in again]
    assert [c.job_id for c in first] != [c.job_id for c in other]
    assert len({c.job_id for c in first}) == len(first)

    by_family = Counter(c.role_family for c in first)
    sizes = Counter(c.role_family for c in pool)
    for family, size in sizes.items():
        assert by_family[family] >= min(10, size)
    assert by_family["other"] == 4  # the whole rare stratum: min(10, 4)

    by_source = Counter(c.source for c in first)
    assert by_source["src_big"] > by_source["src_small"] > 0
    assert 55 <= len(first) <= 65

    ids = [c.job_id for c in pool]
    assert corpus_id(ids) == corpus_id(list(reversed(ids)))
    assert corpus_id(ids) != corpus_id(ids[:-1])
    assert len(corpus_id(ids)) == 64


def test_floor_wins_over_a_small_size() -> None:
    """FR-1: when the floors alone exceed the size, every non-empty family keeps its floor."""
    first = draw_postings(_pool(), size=5, seed=1)
    assert len(first) >= 10 + 10 + 10 + 4


def test_empty_and_oversized_requests() -> None:
    """FR-1: an empty corpus gives an empty sample; a size above the corpus gives all of it."""
    assert draw_postings([], size=10, seed=1) == []
    assert len(draw_postings(_pool(), size=10_000, seed=1)) == len(_pool())


# -- L05: the read-only local reader ----------------------------------------------------

NOW = datetime(2026, 12, 1, tzinfo=UTC)
POLICIES = {
    "ok_a": Publication.AGGREGATE_OK,
    "ok_b": Publication.AGGREGATE_OK,
    "noncom": Publication.AGGREGATE_NONCOMMERCIAL,
    "never": Publication.NEVER,
}


def _seed_db(path: Path) -> None:
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    metadata.create_all(engine)
    with engine.begin() as conn:
        for index, source in enumerate(["ok_a", "ok_b", "noncom", "never", "unlisted"]):
            job_id = f"{source}-1"
            conn.execute(
                insert(job).values(
                    job_id=job_id,
                    source=source,
                    source_job_id=str(index),
                    source_url="https://example.com/x",
                    title="Synthetic Title",
                    company_name="Acme",
                    company_norm="acme",
                    location_raw="London",
                    description_text="synthetic",
                    truncated=False,
                    description_hash="d" * 64,
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                    dedup_cluster_id=job_id,
                    is_canonical=True,
                    pii_stripped=True,
                    schema_version=1,
                )
            )
            conn.execute(
                insert(job_enrichment).values(
                    job_id=job_id,
                    role_family="other",
                    seniority="unknown",
                    work_model="unknown",
                    salary_source="none",
                    enrichment_version="v",
                    provenance={},
                )
            )
    engine.dispose()


def _settings(tmp_path: Path, **extra: object) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data", **extra)  # type: ignore[arg-type]


def test_readonly_local_only_and_policy_filter(tmp_path: Path) -> None:
    """FR-1, NFR-2, T-57: SQLite inside data_dir only, read-only, aggregate_ok sources only."""
    settings = _settings(tmp_path)
    db_file = settings.data_dir / "odyssean.db"
    db_file.parent.mkdir()
    _seed_db(db_file)

    engine: Engine = open_local_readonly(settings)
    with pytest.raises(OperationalError), engine.begin() as conn:
        conn.execute(text("DELETE FROM job"))
    candidates = read_candidates(engine, POLICIES)
    assert sorted(c.source for c in candidates) == ["ok_a", "ok_b"]  # unlisted fails closed
    assert sorted(r.source for r in read_pair_rows(engine, POLICIES)) == ["ok_a", "ok_b"]
    assert sorted(j.source for j in read_open_jobs(engine, POLICIES)) == ["ok_a", "ok_b"]
    engine.dispose()
    assert db_file.stat().st_size > 0

    secret = _settings(tmp_path, database_url=SecretStr("postgresql://user:hunter2@db.example/x"))
    with pytest.raises(SamplingRefusedError) as refused:
        open_local_readonly(secret)
    assert "hunter2" not in str(refused.value)
    with pytest.raises(SamplingRefusedError):
        open_local_readonly(settings, "postgres://user:pw@host/db")

    outside = tmp_path / "elsewhere.db"
    _seed_db(outside)
    with pytest.raises(SamplingRefusedError):
        open_local_readonly(settings, str(outside))
    with pytest.raises(SamplingRefusedError):
        open_local_readonly(settings, str(settings.data_dir / "missing.db"))
    assert not (settings.data_dir / "missing.db").exists()
