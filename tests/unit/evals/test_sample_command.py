"""SPEC-005 FR-1..FR-3 (AC-1, AC-3): `eval sample` on a synthetic local database."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, insert
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.evals.cache import CacheStatus, TextCache
from odyssean.evals.sample_file import read_sample
from odyssean.storage.tables import job, job_enrichment, metadata

NOW = datetime(2026, 12, 1, tzinfo=UTC)
FAMILIES = ("ml_engineer", "data_scientist", "analyst", "other")
runner = CliRunner()


def _seed(path: Path) -> None:
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    metadata.create_all(engine)
    with engine.begin() as conn:
        for index in range(60):
            text = f"Synthetic posting {index} about python and machine learning. " * 3
            job_id = f"greenhouse-{index:03d}"
            cluster = f"cl-{index // 2}"  # pairs of postings share a cluster
            conn.execute(
                insert(job).values(
                    job_id=job_id, source="greenhouse" if index % 5 else "adzuna",
                    source_job_id=str(index), source_url="https://example.com/x",
                    title=f"Synthetic Title {index}", company_name="Acme", company_norm="acme",
                    location_raw="London", description_text=text.strip(), truncated=False,
                    description_hash=hashlib.sha256(text.strip().encode()).hexdigest(),
                    first_seen_at=NOW, last_seen_at=NOW, dedup_cluster_id=cluster,
                    is_canonical=index % 2 == 0, pii_stripped=True, schema_version=1,
                )
            )  # fmt: skip
            conn.execute(
                insert(job_enrichment).values(
                    job_id=job_id, role_family=FAMILIES[index % 4], seniority="mid",
                    work_model="unknown", salary_source="none", enrichment_version="v",
                    provenance={},
                )
            )  # fmt: skip
    engine.dispose()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    directory.mkdir()
    _seed(directory / "odyssean.db")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(directory))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    return directory


def test_sample_draws_three_sets_and_caches_stripped_text(data_dir: Path) -> None:
    """AC-1, AC-3: only aggregate_ok sources, blind items, texts cached and hash-checked."""
    result = runner.invoke(
        app, ["eval", "sample", "--seed", "3", "--postings", "20", "--pairs", "6"]
    )
    assert result.exit_code == 0, result.output
    postings = read_sample(data_dir, "postings")
    pairs = read_sample(data_dir, "pairs")
    relevance = read_sample(data_dir, "relevance")
    assert 20 <= len(postings.items) <= 40  # floors can exceed the size
    assert len(pairs.items) == 6
    assert len(relevance.items) > 0
    assert {i.persona_id for i in relevance.items} == {
        "persona-ml-junior", "persona-ds-mid", "persona-ai-senior",
    }  # fmt: skip
    assert postings.repeats
    assert set(relevance.arms_used) <= {"bm25", "skill_coverage", "hybrid_rrf"}
    ids = {j for s in (postings, pairs, relevance) for i in s.items for j in i.job_ids}
    adzuna = {f"greenhouse-{i:03d}" for i in range(0, 60, 5)}  # rows seeded with source adzuna
    assert ids.isdisjoint(adzuna)

    raw = (data_dir / "eval" / "postings" / "sample.json").read_text(encoding="utf-8")
    assert not {"role_family", "cluster", "similarity", "label"} & set(json.loads(raw))
    cache = TextCache(data_dir, "postings")
    first = postings.items[0]
    found = cache.lookup(first.job_ids[0], first.description_hashes[0])
    assert found.status is CacheStatus.OK


def test_sample_is_seeded(data_dir: Path) -> None:
    """AC-1: the same seed gives the same sample."""
    args = ["eval", "sample", "--seed", "5", "--postings", "15", "--pairs", "4"]
    assert runner.invoke(app, args).exit_code == 0
    first = read_sample(data_dir, "postings")
    assert runner.invoke(app, args).exit_code == 0
    assert read_sample(data_dir, "postings") == first


def test_sample_refuses_postgres_and_foreign_paths(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-1, NFR-2: PostgreSQL and files outside data_dir are refused with exit 3."""
    elsewhere = tmp_path / "other.db"
    _seed(elsewhere)
    outside = runner.invoke(app, ["eval", "sample", "--database", str(elsewhere)])
    assert outside.exit_code == 3
    monkeypatch.setenv("ODYSSEAN_DATABASE_URL", "postgresql://user:hunter2@db.example/x")
    pg = runner.invoke(app, ["eval", "sample"])
    assert pg.exit_code == 3
    assert "hunter2" not in pg.output
    assert not (data_dir / "eval").exists()


def test_sample_does_not_resample_labelled_sets(data_dir: Path) -> None:
    """FR-1: a set with saved labels is never re-sampled."""
    assert runner.invoke(app, ["eval", "sample", "--postings", "10", "--pairs", "4"]).exit_code == 0
    (data_dir / "eval" / "postings" / "labels.local.jsonl").write_text("{}\n", encoding="utf-8")
    again = runner.invoke(app, ["eval", "sample", "--postings", "10", "--pairs", "4"])
    assert again.exit_code == 1
    assert "already has saved labels" in again.output
