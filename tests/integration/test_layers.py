"""FR-28 (AC-28), FR-29: raw / clean / curated tables and layer clearing for rebuilds."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, func, insert, inspect, select, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError, StatementError

from odyssean.config.settings import Settings
from odyssean.storage.engine import create_db_engine, resolve_database_url
from odyssean.storage.layers import Layer, clear_layer
from odyssean.storage.tables import (
    employer,
    job,
    job_enrichment,
    metadata,
    raw_posting,
    reject,
    run,
    sponsor,
)

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
EXPECTED_TABLES = {
    "raw_posting",
    "job",
    "job_enrichment",
    "reject",
    "run",
    "run_lock",
    "run_source",
    "run_event",
    "skill",
    "job_skill",
    "job_observation",
    "snapshot",
    "snapshot_metric",
    "company",
    "source_status",
    "employer",
    "sponsor",
    "dedup_merge",
    "ai_metric",
}


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _populate(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="running"))
        raw_key = conn.execute(
            insert(raw_posting).values(
                run_id="r1",
                source="greenhouse",
                source_job_id="42",
                fetched_at=NOW,
                retain_until=NOW,
                payload={"title": "ML Engineer"},
            )
        ).inserted_primary_key
        assert raw_key is not None
        raw_id = raw_key[0]
        conn.execute(
            insert(job).values(
                job_id="j1",
                raw_posting_id=raw_id,
                source="greenhouse",
                source_job_id="42",
                source_url="https://example.com/jobs/42",
                title="ML Engineer",
                company_name="Acme",
                company_norm="acme",
                location_raw="London",
                description_text="text",
                truncated=False,
                description_hash="abc",
                salary_min=Decimal("50000.50"),
                first_seen_at=NOW,
                last_seen_at=NOW,
                dedup_cluster_id="j1",
                is_canonical=True,
                pii_stripped=True,
                schema_version=1,
            )
        )
        conn.execute(
            insert(job_enrichment).values(
                job_id="j1",
                role_family="ml_engineer",
                seniority="mid",
                work_model="hybrid",
                salary_source="structured",
                skills=[{"label": "python"}],
                enrichment_version="e1",
                provenance={"rules": "baseline"},
            )
        )


def _count(engine: Engine, table_name: str) -> int:
    with engine.connect() as conn:
        return conn.execute(
            select(func.count()).select_from(metadata.tables[table_name])
        ).scalar_one()


def test_tables_are_created(engine: Engine) -> None:
    """AC-28: raw, clean and curated tables (plus support tables) exist."""
    assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES
    assert {raw_posting.name, job.name, job_enrichment.name} <= EXPECTED_TABLES
    assert {reject, run, employer, sponsor}


def test_round_trip_keeps_utc_and_decimal(engine: Engine) -> None:
    _populate(engine)
    with engine.connect() as conn:
        row = conn.execute(select(job)).one()
        raw = conn.execute(select(raw_posting)).one()
    assert row.first_seen_at == NOW
    assert row.first_seen_at.tzinfo is not None
    assert row.salary_min == Decimal("50000.50")
    assert raw.payload == {"title": "ML Engineer"}


def test_naive_datetimes_are_rejected(engine: Engine) -> None:
    """Timestamps must be timezone-aware so UTC is never guessed."""
    with pytest.raises(StatementError, match="timezone-aware"), engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r2", started_at=datetime(2026, 1, 1), status="x"))


def test_job_is_unique_per_source_and_source_job_id(engine: Engine) -> None:
    _populate(engine)
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            insert(job).values(
                job_id="j2",
                source="greenhouse",
                source_job_id="42",
                source_url="https://example.com/jobs/42",
                title="t",
                company_name="c",
                company_norm="c",
                location_raw="l",
                description_text="d",
                truncated=False,
                description_hash="h",
                first_seen_at=NOW,
                last_seen_at=NOW,
                dedup_cluster_id="j2",
                is_canonical=True,
                pii_stripped=True,
                schema_version=1,
            )
        )


def test_clean_rows_must_be_pii_stripped(engine: Engine) -> None:
    """NFR-2: the database itself refuses a row not marked PII-stripped."""
    _populate(engine)
    # pg8000 reports a CHECK violation as ProgrammingError (only unique violations are Integrity)
    with (
        pytest.raises((IntegrityError, ProgrammingError), match="pii_stripped"),
        engine.begin() as conn,
    ):
        conn.execute(update(job).values(pii_stripped=False))


def test_clear_curated_keeps_lower_layers(engine: Engine) -> None:
    """AC-28: clearing curated leaves raw and clean so `process` can rebuild it."""
    _populate(engine)
    with engine.begin() as conn:
        clear_layer(conn, Layer.CURATED)
    assert _count(engine, "job_enrichment") == 0
    assert _count(engine, "job") == 1
    assert _count(engine, "raw_posting") == 1


def test_clear_clean_also_clears_curated_but_not_raw_or_reference(engine: Engine) -> None:
    _populate(engine)
    with engine.begin() as conn:
        conn.execute(insert(employer).values(employer_id="e1", name="Acme", active=True))
        clear_layer(conn, Layer.CLEAN)
    assert _count(engine, "job") == 0
    assert _count(engine, "job_enrichment") == 0
    assert _count(engine, "raw_posting") == 1
    assert _count(engine, "run") == 1
    assert _count(engine, "employer") == 1


def test_clear_raw_clears_everything_derived(engine: Engine) -> None:
    _populate(engine)
    with engine.begin() as conn:
        clear_layer(conn, Layer.RAW)
    assert [_count(engine, t) for t in ("raw_posting", "job", "job_enrichment")] == [0, 0, 0]


def test_deleting_raw_keeps_clean_job_for_retention(engine: Engine) -> None:
    """NFR-2: retention deletes raw payloads without deleting the jobs derived from them."""
    _populate(engine)
    with engine.begin() as conn:
        conn.execute(raw_posting.delete())
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job)).scalar_one() == 1
        assert conn.execute(select(job.c.raw_posting_id)).scalar_one() is None


def test_default_database_is_sqlite_under_data_dir(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path / "nested" / "data")
    engine = create_db_engine(settings)
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
    assert (tmp_path / "nested" / "data" / "odyssean.db").exists()


def test_explicit_database_url_wins(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'custom.db').as_posix()}"
    settings = Settings(_env_file=None, data_dir=tmp_path, database_url=SecretStr(url))
    assert resolve_database_url(settings) == url
    create_db_engine(settings).connect().close()
    assert (tmp_path / "custom.db").exists()
