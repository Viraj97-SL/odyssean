"""Persisted match results and the dismiss and save lists (FR-30, C57).

A run is opened with `start_run`, its ranked rows written with `save_results` and closed with
`finish_run` (status and manifest; the manifest never holds CV text, FR-21). Rows live in the CV
store, so deleting the CV removes them with its runs and marks (FR-7); a late write for a deleted
run fails on the foreign key. A job has at most one mark, `dismissed` or `saved`, kept per CV
across runs. Marks only filter the list: ranks and scores are what the run produced, and nothing
here feeds back into ranking (open question 6).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Connection, Engine, and_, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from odyssean.domain.errors import MatchRunAborted, ProfileNotFound
from odyssean.storage.cv_tables import cv_file, job_mark, match_result, match_run
from odyssean.storage.runs import RunAlreadyActiveError

Mark = Literal["dismissed", "saved"]
RUNNING: Final = "running"
ABANDONED: Final = "abandoned"
DEFAULT_LEASE: Final = timedelta(hours=1)


class StoredMatch(BaseModel):
    """One ranked row; `detail` holds filters, flags, gaps and evidence references."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    rank: int
    score: float
    stage_scores: dict[str, float]
    ordered_by: str
    detail: dict[str, Any] = {}
    mark: Mark | None = None


class ResultsStore:
    """Read and write match runs, results and marks in the CV store."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def start_run(self, run_id: str, cv_id: str, now: datetime) -> None:
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    insert(match_run).values(
                        run_id=run_id, cv_id=cv_id, started_at=now, status=RUNNING
                    )
                )
        except IntegrityError as exc:
            raise ProfileNotFound("no such CV is stored") from exc

    def claim_run(
        self, run_id: str, cv_id: str, now: datetime, lease: timedelta = DEFAULT_LEASE
    ) -> None:
        """Open a run unless this CV already has one running; one past its lease is abandoned.

        The same lease idea as `storage.runs`, kept per CV in the CV store. Raises
        `RunAlreadyActiveError` while another run is live and `ProfileNotFound` for an unknown CV.
        """
        try:
            with self._engine.begin() as conn:
                self._claim(conn, run_id, cv_id, now, lease)
        except IntegrityError as exc:
            raise ProfileNotFound("no such CV is stored") from exc

    @staticmethod
    def _claim(conn: Connection, run_id: str, cv_id: str, now: datetime, lease: timedelta) -> None:
        conn.execute(
            update(match_run)
            .where(
                match_run.c.cv_id == cv_id,
                match_run.c.status == RUNNING,
                match_run.c.started_at < now - lease,
            )
            .values(status=ABANDONED, finished_at=now)
        )
        live = conn.execute(
            select(match_run.c.run_id).where(
                match_run.c.cv_id == cv_id, match_run.c.status == RUNNING
            )
        ).first()
        if live is not None:
            raise RunAlreadyActiveError("a match run for this CV is already running")
        conn.execute(
            insert(match_run).values(run_id=run_id, cv_id=cv_id, started_at=now, status=RUNNING)
        )

    def run_status(self, run_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                select(match_run.c.status).where(match_run.c.run_id == run_id)
            ).scalar()

    def save_results(self, run_id: str, matches: list[StoredMatch]) -> None:
        rows = [
            {
                "run_id": run_id,
                "job_id": m.job_id,
                "rank": m.rank,
                "final_score": m.score,
                "stage_scores": m.stage_scores,
                "ordered_by": m.ordered_by,
                "detail": m.detail,
            }
            for m in matches
        ]
        try:
            with self._engine.begin() as conn:
                if rows:
                    conn.execute(insert(match_result), rows)
        except IntegrityError as exc:
            raise MatchRunAborted("the match run no longer exists (its CV was deleted)") from exc

    def finish_run(self, run_id: str, status: str, manifest: dict[str, Any], now: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(match_run)
                .where(match_run.c.run_id == run_id)
                .values(status=status, manifest=manifest, finished_at=now)
            )

    def manifest(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(match_run.c.manifest).where(match_run.c.run_id == run_id)
            ).first()
        return None if row is None else row[0]

    def latest_run_id(self, cv_id: str) -> str | None:
        stmt = (
            select(match_run.c.run_id)
            .where(match_run.c.cv_id == cv_id, match_run.c.status != RUNNING)
            .order_by(match_run.c.started_at.desc(), match_run.c.run_id.desc())
            .limit(1)
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def list_results(
        self,
        cv_id: str,
        *,
        run_id: str | None = None,
        include_dismissed: bool = False,
        saved_only: bool = False,
    ) -> list[StoredMatch]:
        """Results of `run_id` (default: the CV's latest finished run), in rank order."""
        chosen = run_id or self.latest_run_id(cv_id)
        if chosen is None:
            return []
        stmt = (
            select(match_result, job_mark.c.mark)
            .select_from(
                match_result.outerjoin(
                    job_mark,
                    and_(job_mark.c.cv_id == cv_id, job_mark.c.job_id == match_result.c.job_id),
                )
            )
            .where(match_result.c.run_id == chosen)
            .order_by(match_result.c.rank, match_result.c.job_id)
        )
        if saved_only:
            stmt = stmt.where(job_mark.c.mark == "saved")
        elif not include_dismissed:
            stmt = stmt.where(job_mark.c.mark.is_(None) | (job_mark.c.mark != "dismissed"))
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).all()
        return [_to_match(row) for row in rows]

    def dismiss(self, cv_id: str, job_id: str, now: datetime) -> None:
        self._set_mark(cv_id, job_id, "dismissed", now)

    def save(self, cv_id: str, job_id: str, now: datetime) -> None:
        self._set_mark(cv_id, job_id, "saved", now)

    def clear_mark(self, cv_id: str, job_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                delete(job_mark).where(job_mark.c.cv_id == cv_id, job_mark.c.job_id == job_id)
            )

    def _set_mark(self, cv_id: str, job_id: str, mark: Mark, now: datetime) -> None:
        with self._engine.begin() as conn:
            if (
                conn.execute(select(cv_file.c.cv_id).where(cv_file.c.cv_id == cv_id)).first()
                is None
            ):
                raise ProfileNotFound("no such CV is stored")
            key = (job_mark.c.cv_id == cv_id, job_mark.c.job_id == job_id)
            changed = conn.execute(
                update(job_mark).where(*key).values(mark=mark, marked_at=now)
            ).rowcount
            if not changed:
                conn.execute(
                    insert(job_mark).values(cv_id=cv_id, job_id=job_id, mark=mark, marked_at=now)
                )


def _to_match(row: Any) -> StoredMatch:
    return StoredMatch(
        job_id=row.job_id,
        rank=row.rank,
        score=row.final_score,
        stage_scores=row.stage_scores,
        ordered_by=row.ordered_by,
        detail=row.detail or {},
        mark=row.mark,
    )
