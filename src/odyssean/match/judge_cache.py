"""Judge score cache persisted in the CV store (NFR-5, FR-7, C55 follow-up).

The key is the judge's content hash (prompt version, provider, redacted-view hash, posting-text
hash), so unchanged inputs are free in a second process. Rows carry the `cv_id` they were scored
for, so deleting a CV removes them (`cv.delete`); the key is a hash and the score a number, never
CV text. Implements the small mapping protocol `LLMJudge` uses.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import Engine, insert, select, update

from odyssean.storage.cv_tables import judge_cache


class PersistentJudgeCache:
    """`ScoreCache` over the `judge_cache` table for one CV."""

    def __init__(
        self,
        engine: Engine,
        cv_id: str,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._cv_id = cv_id
        self._now = now

    def _where(self, key: str) -> tuple[object, object]:
        return judge_cache.c.cv_id == self._cv_id, judge_cache.c.cache_key == key

    def _lookup(self, key: str) -> float | None:
        stmt = select(judge_cache.c.score).where(*self._where(key))  # type: ignore[arg-type]
        with self._engine.connect() as conn:
            value = conn.execute(stmt).scalar()
        return None if value is None else float(value)

    def __contains__(self, key: str) -> bool:
        return self._lookup(key) is not None

    def __getitem__(self, key: str) -> float:
        value = self._lookup(key)
        if value is None:
            raise KeyError(key)
        return value

    def __setitem__(self, key: str, score: float) -> None:
        with self._engine.begin() as conn:
            changed = conn.execute(
                update(judge_cache).where(*self._where(key)).values(score=score)  # type: ignore[arg-type]
            ).rowcount
            if not changed:
                conn.execute(
                    insert(judge_cache).values(
                        cv_id=self._cv_id, cache_key=key, score=score, created_at=self._now()
                    )
                )
