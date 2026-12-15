"""Judge score cache persisted in the CV store (NFR-5, FR-7, C55 follow-up).

The key is the judge's content hash (prompt version, provider, redacted-view hash, posting-text
hash), so unchanged inputs are free in a second process. Rows carry the `cv_id` they were scored
for, so deleting a CV removes them (`cv.delete`); the key is a hash and the score a number, never
CV text. Each row also stores the SHA-256 of the prompt that produced it (FR-29): an entry whose
hash differs from the cache's current prompt hash is a miss, so editing the prompt file
invalidates old scores. Implements the small mapping protocol `LLMJudge` uses.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, Engine, and_, insert, select, update

from odyssean.match.judge import JUDGE_PROMPT_HASH
from odyssean.storage.cv_tables import judge_cache


class PersistentJudgeCache:
    """`ScoreCache` over the `judge_cache` table for one CV."""

    def __init__(
        self,
        engine: Engine,
        cv_id: str,
        *,
        prompt_hash: str = JUDGE_PROMPT_HASH,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._cv_id = cv_id
        self._prompt_hash = prompt_hash
        self._now = now

    def _where(self, key: str) -> ColumnElement[bool]:
        return and_(judge_cache.c.cv_id == self._cv_id, judge_cache.c.cache_key == key)

    def _current(self, key: str) -> ColumnElement[bool]:
        """The row for `key` scored under this cache's prompt hash."""
        return and_(self._where(key), judge_cache.c.prompt_hash == self._prompt_hash)

    def _lookup(self, key: str) -> float | None:
        stmt = select(judge_cache.c.score).where(self._current(key))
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
                update(judge_cache)
                .where(self._where(key))
                .values(score=score, prompt_hash=self._prompt_hash)
            ).rowcount
            if not changed:
                conn.execute(
                    insert(judge_cache).values(
                        cv_id=self._cv_id,
                        cache_key=key,
                        score=score,
                        prompt_hash=self._prompt_hash,
                        created_at=self._now(),
                    )
                )
