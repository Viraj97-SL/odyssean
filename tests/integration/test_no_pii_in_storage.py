"""FR-15, NFR-2 (AC-15): after the PII strip, nothing personal reaches any stored column."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, insert, select

from atalanta.config.settings import Settings
from atalanta.domain.raw import RawPosting
from atalanta.pii.posting import strip_raw_posting
from atalanta.storage.engine import create_db_engine
from atalanta.storage.tables import metadata, raw_posting, run

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
PLANTED = [
    "jane.doe@talent.example",
    "tom [at] agency dot example",
    "07700 900123",
    "020 7946 0958",
    "linkedin.com/in/jane-doe-1234",
    "@janedoe_ml",
    "Jane Doe",
    "Tom Brown",
]


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    eng = create_db_engine(Settings(_env_file=None, data_dir=tmp_path))
    metadata.create_all(eng)
    return eng


def _postings() -> list[RawPosting]:
    description = (
        "ML Engineer role. Contact: Jane Doe, jane.doe@talent.example or 07700 900123.\n"
        "Profile linkedin.com/in/jane-doe-1234. Twitter @janedoe_ml.\n"
        "Kind regards,\nTom Brown"
    )
    return [
        RawPosting(
            source="hn",
            source_job_id=str(i),
            fetched_at=NOW,
            title="ML Engineer (ask for Jane Doe)",
            company_name="Acme Ltd",
            description=description,
            payload={
                "recruiter": "Jane Doe",
                "by": "Tom Brown",
                "contact": {"email": "tom [at] agency dot example", "phone": "020 7946 0958"},
                "text": description,
            },
        )
        for i in range(3)
    ]


def test_no_planted_pii_in_any_stored_value(engine: Engine) -> None:
    """AC-15: strip, persist, read everything back; none of the planted values is present."""
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="running"))
        for posting in _postings():
            cleaned = strip_raw_posting(posting).posting
            conn.execute(
                insert(raw_posting).values(
                    run_id="r1",
                    source=cleaned.source,
                    source_job_id=cleaned.source_job_id,
                    fetched_at=cleaned.fetched_at,
                    retain_until=cleaned.fetched_at + timedelta(days=90),
                    payload={
                        **cleaned.payload,
                        "title": cleaned.title,
                        "company": cleaned.company_name,
                        "description": cleaned.description,
                    },
                )
            )
    with engine.connect() as conn:
        stored = repr([tuple(row) for row in conn.execute(select(raw_posting)).all()])
    assert "Acme Ltd" in stored  # company name preserved
    leaked = [value for value in PLANTED if value.lower() in stored.lower()]
    assert leaked == []
