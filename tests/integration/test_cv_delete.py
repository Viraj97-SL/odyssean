"""FR-7, AC-7, T-40 (C30): one call removes a CV and everything derived from it, verifiably."""

import io
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from sqlalchemy import Engine, func, insert, select
from sqlalchemy.exc import IntegrityError

from odyssean.config.settings import Settings
from odyssean.cv.delete import delete_cv, ensure_run_active, verify_cv_deleted
from odyssean.cv.ingest import CVRecord, add_cv
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.profile_store import save_parsed_profile
from odyssean.domain.errors import MatchRunAborted, ProfileNotFound
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import (
    consent,
    counters,
    cv_file,
    embedding,
    explanation_cache,
    match_result,
    match_run,
    profile,
    redacted_text,
)

NOW = datetime(2026, 12, 13, tzinfo=UTC)


def make_pdf(pages: int) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, invariant=1)
    for number in range(pages):
        pdf.drawString(72, 720, f"Synthetic page {number + 1}")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


RUN_ID = "run_1"
OTHER_RUN_ID = "run_other"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[tuple[Engine, Settings]]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    yield engine, settings
    engine.dispose()


def _populate(engine: Engine, settings: Settings, name: str, pages: int) -> CVRecord:
    """A CV with a file, profile, redacted text, embedding, a running match run, a result and a
    cached explanation, plus consent and a counter that must survive deletion."""
    source = settings.data_dir.parent / name
    source.write_bytes(make_pdf(pages))
    record = add_cv(engine, settings, source)
    parsed = parse_cv_text(
        "Alex Example\nSkills\nPython\n",
        source_file_hash=record.content_hash,
        parse_method="pdfplumber",
    )
    save_parsed_profile(engine, record.cv_id, parsed)
    run_id = RUN_ID if pages == 1 else OTHER_RUN_ID
    with engine.begin() as conn:
        conn.execute(
            insert(redacted_text).values(
                cv_id=record.cv_id, text="[REDACTED] Python", redactor_version="1", created_at=NOW
            )
        )
        conn.execute(
            insert(embedding).values(
                model_id=f"m{pages}",
                content_hash=f"h{pages}",
                cv_id=record.cv_id,
                dim=2,
                vector=b"\x00" * 8,
                created_at=NOW,
            )
        )
        conn.execute(
            insert(match_run).values(
                run_id=run_id, cv_id=record.cv_id, started_at=NOW, status="running"
            )
        )
        conn.execute(
            insert(match_result).values(
                run_id=run_id,
                job_id="job_1",
                rank=1,
                final_score=0.5,
                stage_scores={},
                ordered_by="final",
            )
        )
        conn.execute(
            insert(explanation_cache).values(
                cache_key=f"k{pages}",
                cv_id=record.cv_id,
                job_id="job_1",
                payload={},
                created_at=NOW,
            )
        )
    return record


def _count(engine: Engine, table: object) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar_one()  # type: ignore[arg-type]


def test_verify_empty(store: tuple[Engine, Settings]) -> None:
    """AC-7: after deletion the file, profile, redacted text, embeddings, results and cached
    explanations are gone, the verify listing is empty, consent and counters remain, and a
    second CV is untouched."""
    engine, settings = store
    doomed = _populate(engine, settings, "a.pdf", pages=1)
    kept = _populate(engine, settings, "b.pdf", pages=2)
    with engine.begin() as conn:
        conn.execute(insert(consent).values(provider="gemini", text_version="1", granted_at=NOW))
        conn.execute(insert(counters).values(name="llm_calls", value=3, updated_at=NOW))
    assert verify_cv_deleted(engine, settings, doomed.cv_id) != []

    report = delete_cv(engine, settings, doomed.cv_id)

    assert report.cv_id == doomed.cv_id
    assert report.aborted_runs == (RUN_ID,)
    assert verify_cv_deleted(engine, settings, doomed.cv_id) == []
    assert not Path(doomed.stored_path).exists()
    for table in (
        cv_file,
        profile,
        redacted_text,
        embedding,
        match_run,
        match_result,
        explanation_cache,
    ):
        assert _count(engine, table) == 1, table.name  # only the other CV's row is left
    assert Path(kept.stored_path).exists()
    assert (_count(engine, consent), _count(engine, counters)) == (1, 1)
    assert verify_cv_deleted(engine, settings, kept.cv_id) != []


def test_verify_lists_leftovers(store: tuple[Engine, Settings]) -> None:
    """T-40: the verify listing names an artefact that deletion missed (a stray file)."""
    engine, settings = store
    record = _populate(engine, settings, "a.pdf", pages=1)
    delete_cv(engine, settings, record.cv_id)
    stray = Path(record.stored_path)
    stray.write_bytes(b"leftover")
    listing = verify_cv_deleted(engine, settings, record.cv_id)
    assert len(listing) == 1
    assert "file" in listing[0]
    assert record.content_hash not in listing[0]  # the listing never echoes CV-derived text


def test_delete_unknown_cv_raises(store: tuple[Engine, Settings]) -> None:
    engine, settings = store
    with pytest.raises(ProfileNotFound):
        delete_cv(engine, settings, "cv_missing")


def test_delete_during_run_aborts(store: tuple[Engine, Settings]) -> None:
    """AC-7: an in-flight match run notices the deletion at its next checkpoint, raises a typed
    abort, and cannot write results back (the store refuses rows for the removed run)."""
    engine, settings = store
    record = _populate(engine, settings, "a.pdf", pages=1)
    ensure_run_active(engine, RUN_ID)  # still fine before deletion

    delete_cv(engine, settings, record.cv_id)

    with pytest.raises(MatchRunAborted):
        ensure_run_active(engine, RUN_ID)
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            insert(match_result).values(
                run_id=RUN_ID,
                job_id="job_2",
                rank=2,
                final_score=0.1,
                stage_scores={},
                ordered_by="final",
            )
        )
    assert verify_cv_deleted(engine, settings, record.cv_id) == []
