"""CV deletion and its verification (FR-7, AC-7, T-40, C30). With `ingest` and `profile_store`
this is a writer of the CV store (the C03 allowlist names it).

`delete_cv` removes, in one transaction, every row that derives from the CV (explanation cache,
match results and runs, dismiss and save marks, judge scores, embeddings, redacted text,
profile, file record), then the stored file and any migration snapshot of the store (a snapshot
is a full copy and would keep the CV), then
compacts a SQLite store so deleted pages do not linger. `consent` and `counters` hold no CV
content and stay. `verify_cv_deleted` lists what is still there; the listing names kinds of
artefact only, never CV-derived text. A match run reads its CV through `ensure_run_active`
between stages: once the CV is deleted the run's row is gone, so it raises `MatchRunAborted`,
and the store's foreign keys refuse any late write for the removed run.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, delete, select, text
from sqlalchemy.engine import Connection

from odyssean.config.settings import Settings
from odyssean.cv.ingest import CV_FILES_DIRNAME
from odyssean.domain.errors import MatchRunAborted, ProfileNotFound
from odyssean.storage.cv_store import CV_BACKUP_DIRNAME, cv_store_path
from odyssean.storage.cv_tables import (
    cv_file,
    embedding,
    explanation_cache,
    job_mark,
    judge_cache,
    match_result,
    match_run,
    profile,
    redacted_text,
)

RUNNING: Final = "running"
_CV_ID_PREFIX: Final = "cv_"
_CV_KEYED: Final = (
    explanation_cache,
    embedding,
    redacted_text,
    profile,
    job_mark,
    judge_cache,
)


@dataclass(frozen=True)
class DeleteReport:
    """What a deletion did; `aborted_runs` are the runs that were still running."""

    cv_id: str
    aborted_runs: tuple[str, ...]
    files_removed: int


def _run_ids(conn: Connection, cv_id: str) -> list[str]:
    rows = conn.execute(select(match_run.c.run_id).where(match_run.c.cv_id == cv_id))
    return [row.run_id for row in rows]


def _remove_rows(conn: Connection, cv_id: str) -> tuple[str, ...]:
    """Delete all rows of `cv_id`; return the ids of runs that were still running."""
    running = conn.execute(
        select(match_run.c.run_id).where(match_run.c.cv_id == cv_id, match_run.c.status == RUNNING)
    )
    aborted = tuple(sorted(row.run_id for row in running))
    runs = _run_ids(conn, cv_id)
    if runs:
        conn.execute(delete(match_result).where(match_result.c.run_id.in_(runs)))
    conn.execute(delete(match_run).where(match_run.c.cv_id == cv_id))
    for table in _CV_KEYED:
        conn.execute(delete(table).where(table.c.cv_id == cv_id))
    conn.execute(delete(cv_file).where(cv_file.c.cv_id == cv_id))
    return aborted


def _files_for(settings: Settings, cv_id: str) -> list[Path]:
    """Stored copies of this CV: named by content hash, whose prefix is in the CV id."""
    prefix = cv_id.removeprefix(_CV_ID_PREFIX)
    directory = cv_store_path(settings).parent / CV_FILES_DIRNAME
    return sorted(directory.glob(f"{prefix}*")) if directory.is_dir() and prefix else []


def _snapshots(settings: Settings) -> list[Path]:
    directory = cv_store_path(settings).parent / CV_BACKUP_DIRNAME
    return sorted(p for p in directory.glob("*") if p.is_file()) if directory.is_dir() else []


def _compact(engine: Engine) -> None:
    """Rewrite a SQLite store so deleted rows leave no pages behind."""
    if engine.dialect.name != "sqlite":
        return
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM"))


def delete_cv(engine: Engine, settings: Settings, cv_id: str) -> DeleteReport:
    """Remove the CV and everything derived from it; raise `ProfileNotFound` for an unknown id."""
    with engine.begin() as conn:
        known = conn.execute(select(cv_file.c.cv_id).where(cv_file.c.cv_id == cv_id)).first()
        if known is None:
            raise ProfileNotFound("no such CV is stored")
        aborted = _remove_rows(conn, cv_id)
    doomed = [*_files_for(settings, cv_id), *_snapshots(settings)]
    for path in doomed:
        path.unlink(missing_ok=True)
    _compact(engine)
    return DeleteReport(cv_id, aborted, len(doomed))


def _rows_left(engine: Engine, cv_id: str) -> list[str]:
    left: list[str] = []
    with engine.connect() as conn:
        for table in (cv_file, *_CV_KEYED, match_run):
            found = conn.execute(select(table.c.cv_id).where(table.c.cv_id == cv_id)).first()
            if found is not None:
                left.append(f"row in {table.name}")
        orphans = conn.execute(
            select(match_result.c.run_id)
            .join(match_run, match_run.c.run_id == match_result.c.run_id)
            .where(match_run.c.cv_id == cv_id)
        ).first()
        if orphans is not None:
            left.append("row in match_result")
    return left


def verify_cv_deleted(engine: Engine, settings: Settings, cv_id: str) -> list[str]:
    """Artefacts of `cv_id` that still exist; an empty list means the deletion is complete."""
    left = _rows_left(engine, cv_id)
    left += [f"file in {CV_FILES_DIRNAME}/" for _ in _files_for(settings, cv_id)]
    left += [f"snapshot in {CV_BACKUP_DIRNAME}/" for _ in _snapshots(settings)]
    return left


def ensure_run_active(engine: Engine, run_id: str) -> None:
    """Checkpoint for a match run: raise `MatchRunAborted` if its CV was deleted meanwhile."""
    with engine.connect() as conn:
        row = conn.execute(select(match_run.c.run_id).where(match_run.c.run_id == run_id)).first()
    if row is None:
        raise MatchRunAborted("the CV was deleted while the match run was in progress")
