"""A throwaway matching arena for the evaluation harnesses (FR-27, FR-33, C62, C64).

The labelled posting pools are normalised and enriched through the real offline pipeline into a
temporary jobs database, next to a temporary CV store. `rank` then runs the real orchestrator
(`match.run.run_match`) on a `ScoringView`, so a harness measures the shipped code path and not a
copy of it. Everything is local and deleted on exit; with no extra installed the run is degraded
(BM25 and skill coverage), which is what the CI gates use.
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, insert, select

from odyssean.config.settings import MatchingSettings, Settings
from odyssean.match.filters import HardFilters
from odyssean.match.run import MatchOutcome, MatchRequest, MatchServices, run_match
from odyssean.metrics.golden import GoldenItem
from odyssean.metrics.replay import REPLAY_SOURCE, replay_postings, seed_replay
from odyssean.pipeline.stages import process_offline
from odyssean.profile.models import ScoringView
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import cv_file
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job

ARENA_CV_ID: Final = "cv_arena"
_EPOCH: Final = datetime(2026, 1, 5, tzinfo=UTC)


@dataclass
class MatchArena:
    """Two temporary databases and a counter for unique run ids."""

    jobs: Engine
    cv_store: Engine
    job_ids: dict[str, str]  # posting id (the golden item id) -> job id
    _runs: int = 0

    def rank(
        self,
        view: ScoringView,
        *,
        top: int,
        settings: MatchingSettings | None = None,
        services: MatchServices | None = None,
    ) -> MatchOutcome:
        """One orchestrator run for `view` over every stored job."""
        self._runs += 1
        request = MatchRequest(
            cv_id=ARENA_CV_ID,
            view=view,
            filters=HardFilters(),
            run_id=f"arena-{self._runs}",
            top=top,
        )
        return run_match(
            request,
            job_engine=self.jobs,
            cv_engine=self.cv_store,
            settings=settings or MatchingSettings(),
            services=services,
            clock=lambda: _EPOCH,
        )


def _job_ids(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(select(job.c.source_job_id, job.c.job_id))
        return {str(r.source_job_id): str(r.job_id) for r in rows}


def _register_cv(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(cv_file).values(
                cv_id=ARENA_CV_ID,
                content_hash="arena",
                extension=".pdf",
                size_bytes=1,
                page_count=1,
                stored_path="arena",
                created_at=_EPOCH,
            )
        )


@contextmanager
def match_arena(items: list[GoldenItem], settings: Settings | None = None) -> Iterator[MatchArena]:
    """Build the arena from labelled postings; the databases are deleted on exit."""
    base = settings or Settings(_env_file=None)
    with tempfile.TemporaryDirectory(prefix="odyssean-arena-") as tmp:
        local = base.model_copy(update={"data_dir": Path(tmp), "database_url": None})
        jobs = create_db_engine(local)
        cv_store = ensure_cv_store(local)
        try:
            postings, _ = replay_postings(items)
            seed_replay(jobs, local, postings)
            process_offline(jobs, local, "raw", frozenset({REPLAY_SOURCE}))
            migrate_cv_store(cv_store, local)
            _register_cv(cv_store)
            yield MatchArena(jobs, cv_store, _job_ids(jobs))
        finally:
            jobs.dispose()
            cv_store.dispose()
