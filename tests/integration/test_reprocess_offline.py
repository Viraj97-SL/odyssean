"""FR-28, FR-30 (AC-28, AC-30): rebuilding downstream layers offline, identically."""

import socket
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select

from atalanta.config.settings import Settings
from atalanta.domain.raw import RawPosting
from atalanta.normalise.store import normalise_postings
from atalanta.pipeline.stages import build_stages, process_offline
from atalanta.storage.tables import dedup_merge, job, job_enrichment, metadata, raw_posting, run

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
SETTINGS = Settings(_env_file=None)
BODY = (
    "We are hiring a machine learning engineer to build PyTorch models for our London team. "
    "Salary £60,000 - £80,000 per annum. Hybrid working. Visa sponsorship is not available."
)


def _raw(source: str, job_id: str, *, at: datetime = NOW, **changes: Any) -> RawPosting:
    fields: dict[str, Any] = {
        "source": source,
        "source_job_id": job_id,
        "fetched_at": at,
        "title": "Machine Learning Engineer",
        "company_name": "Acme Analytics Ltd",
        "location_raw": "London",
        "source_url": f"https://example.com/{source}/{job_id}",
        "description": BODY,
        "workplace_type_raw": "Hybrid",
    }
    return RawPosting(**{**fields, **changes})


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    postings = [
        _raw("greenhouse", "1"),
        _raw("lever", "9"),  # the same role on another source: an exact-key duplicate
        _raw("greenhouse", "2", title="Data Scientist", description="Python and SQL analysis."),
        _raw("greenhouse", "1", at=NOW + timedelta(days=7)),  # a second sighting
    ]
    with db_engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="ok"))
        normalise_postings(
            conn, "r1", postings, description_max_chars=15_000, raw_retention_days=90
        )
    return db_engine


def _dump(engine: Engine) -> dict[str, list[Any]]:
    with engine.connect() as conn:
        return {
            "job": [
                tuple(r)
                for r in conn.execute(
                    select(
                        job.c.job_id,
                        job.c.raw_posting_id,
                        job.c.first_seen_at,
                        job.c.last_seen_at,
                        job.c.dedup_cluster_id,
                        job.c.is_canonical,
                    ).order_by(job.c.job_id)
                )
            ],
            "curated": [
                tuple(r)
                for r in conn.execute(select(job_enrichment).order_by(job_enrichment.c.job_id))
            ],
            "merges": [
                tuple(r)[1:]
                for r in conn.execute(select(dedup_merge).order_by(dedup_merge.c.job_id))
            ],
        }


def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("network used during an offline rebuild")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_process_from_raw_rebuilds_clean_and_curated_without_network(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-30: with the network disabled, process --from raw rebuilds clean and curated."""
    first = process_offline(engine, SETTINGS, "raw")
    assert (first.normalised, first.enriched) == (3, 3)
    assert first.merged == 1
    before = _dump(engine)
    with engine.begin() as conn:
        conn.execute(job_enrichment.delete())
        conn.execute(job.delete())
    _no_network(monkeypatch)
    again = process_offline(engine, SETTINGS, "raw")
    assert again == first
    assert _dump(engine) == before
    with engine.connect() as conn:
        seen = conn.execute(
            select(job.c.first_seen_at, job.c.last_seen_at).where(job.c.source_job_id == "1")
        ).one()
    assert seen.last_seen_at == NOW + timedelta(days=7)
    assert seen.first_seen_at == NOW


def test_rebuild_curated_identical(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-28: deleting curated and re-running `process` rebuilds it identically."""
    process_offline(engine, SETTINGS, "raw")
    before = _dump(engine)
    assert before["curated"]
    with engine.begin() as conn:
        conn.execute(job_enrichment.delete())
    _no_network(monkeypatch)
    result = process_offline(engine, SETTINGS, "clean")
    assert result.enriched == 3
    assert _dump(engine) == before


def test_rebuild_keeps_the_raw_layer(engine: Engine) -> None:
    with engine.connect() as conn:
        raw_before = conn.execute(select(func.count()).select_from(raw_posting)).scalar_one()
    process_offline(engine, SETTINGS, "raw")
    with engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(raw_posting)).scalar_one() == raw_before
        )


def test_default_stage_order() -> None:
    """Normalise, dedup, lifecycle, enrich (T47 notes, T56)."""
    assert [s.name for s in build_stages(SETTINGS)] == ["normalise", "dedup", "lifecycle", "enrich"]
