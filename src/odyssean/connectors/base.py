"""The `Connector` protocol and the context a connector runs in (FR-3, SPEC-001 8.2).

A connector declares a `SourcePolicy`, then yields `RawPosting` records from `fetch`. It gets
everything it may use through `FetchContext`: its own constrained HTTP client, the run id, the
employer slice it should fetch, a cap, and a `FetchStats` it updates. Connectors raise the typed
errors of `odyssean.domain.errors` and never catch broad exceptions.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from odyssean.connectors.http.client import SourceClient
from odyssean.domain.employer import Employer
from odyssean.domain.policy import SourcePolicy
from odyssean.domain.raw import RawPosting


@dataclass
class FetchStats:
    """What one connector fetch did. `complete` is False for a partial fetch (FR-31)."""

    postings_yielded: int = 0
    pages_fetched: int = 0
    detail_failures: int = 0  # per-posting detail requests that failed and were hidden
    complete: bool = True
    incomplete_reasons: list[str] = field(default_factory=list)

    def mark_incomplete(self, reason: str) -> None:
        """Record that the fetch did not see the whole source, so jobs must not be closed."""
        self.complete = False
        self.incomplete_reasons.append(reason)


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class FetchContext:
    """Per-run, per-source inputs for `Connector.fetch`."""

    http: SourceClient
    run_id: str
    employers: tuple[Employer, ...] = ()
    max_postings: int | None = None
    stats: FetchStats = field(default_factory=FetchStats)
    now: Callable[[], datetime] = _utc_now
    # Board check only: when set, an ATS connector records here, by board slug, the company name
    # the vendor's own response states. Never copied onto a posting (`company_name` stays the
    # registry name); a board whose vendor states no name has no entry.
    board_names: dict[str, str] | None = None

    @property
    def source_id(self) -> str:
        return self.http.source_id

    def cap_reached(self) -> bool:
        """True once `max_postings` postings have been produced."""
        return self.max_postings is not None and self.stats.postings_yielded >= self.max_postings

    def posting(self, *, source_job_id: str, **fields: Any) -> RawPosting:
        """Build a `RawPosting` stamped with source, run id and fetch time; counts it in stats."""
        posting = RawPosting(
            source=self.source_id,
            source_job_id=source_job_id,
            fetched_at=self.now(),
            run_id=self.run_id,
            **fields,
        )
        self.stats.postings_yielded += 1
        return posting


@runtime_checkable
class Connector(Protocol):
    """A source of postings. `fetch` is an async generator."""

    policy: SourcePolicy

    def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]: ...
