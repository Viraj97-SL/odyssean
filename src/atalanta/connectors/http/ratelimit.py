"""Per-source request pacing: a token bucket plus an optional daily quota (FR-14)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from atalanta.domain.errors import RateLimited
from atalanta.domain.policy import RateLimit

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]
SECONDS_PER_MINUTE = 60.0


class RequestPacer:
    """Allows `burst` requests at once, then `requests_per_minute` on average."""

    def __init__(self, source_id: str, limit: RateLimit, *, clock: Clock, sleep: Sleep) -> None:
        self._source_id = source_id
        self._limit = limit
        self._clock = clock
        self._sleep = sleep
        self._refill_per_second = limit.requests_per_minute / SECONDS_PER_MINUTE
        self._tokens = float(limit.burst)
        self._updated = clock()
        self._lock = asyncio.Lock()
        self._quota_day = datetime.now(UTC).date()
        self._used_today = 0

    def _refill(self) -> None:
        now = self._clock()
        gained = (now - self._updated) * self._refill_per_second
        self._tokens = min(float(self._limit.burst), self._tokens + gained)
        self._updated = now

    def _consume_daily_quota(self) -> None:
        quota = self._limit.daily_quota
        if quota is None:
            return
        today = datetime.now(UTC).date()
        if today != self._quota_day:
            self._quota_day, self._used_today = today, 0
        if self._used_today >= quota:
            raise RateLimited(f"daily quota of {quota} requests used up", source=self._source_id)
        self._used_today += 1

    async def acquire(self) -> None:
        """Wait until a request may be sent, then count it."""
        async with self._lock:
            self._consume_daily_quota()
            self._refill()
            while self._tokens < 1.0:
                await self._sleep((1.0 - self._tokens) / self._refill_per_second)
                self._refill()
            self._tokens -= 1.0
