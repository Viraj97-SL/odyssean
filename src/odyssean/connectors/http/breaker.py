"""Circuit breaker: stop a source after N consecutive failed requests in a run (NFR-3)."""

from __future__ import annotations

from odyssean.domain.errors import SourceUnavailable


class CircuitBreaker:
    def __init__(self, source_id: str, *, failure_threshold: int) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        self._source_id = source_id
        self._threshold = failure_threshold
        self._consecutive_failures = 0

    @property
    def is_open(self) -> bool:
        return self._consecutive_failures >= self._threshold

    def check(self) -> None:
        """Raise before any request is made if the breaker has opened."""
        if self.is_open:
            raise SourceUnavailable(
                f"circuit open after {self._consecutive_failures} consecutive failures",
                source=self._source_id,
            )

    def record_success(self) -> None:
        self._consecutive_failures = 0

    def record_failure(self) -> None:
        self._consecutive_failures += 1
