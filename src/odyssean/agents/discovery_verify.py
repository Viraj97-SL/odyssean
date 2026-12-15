"""Board verification for the discovery agent: the `sources check` path on one ATS board (FR-38).

`SourcesCheckVerifier` runs exactly what `odyssean sources check` runs for an ATS vendor:
`checkable_sources` (the vendor must be enabled) and `fetch_source` with the same 5-posting
sample, on a client bound to the connector's declared hosts. A vendor that is not a declared ATS
is refused before any request is made. What comes back is a typed `BoardCheck`; the text in it
(company name as reported, posting titles) is untrusted and is fenced before a model sees it.

The reported company name is the one the connector layer reports for the board. The shipped
connectors take it from the registry entry they are given, so for a probe it is the board slug
unless a vendor's API names the company; the name match (`discovery_acceptance`) is built for
that.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry
from odyssean.domain.employer import ATS_VENDORS, Employer, make_employer_id
from odyssean.domain.errors import PolicyViolation
from odyssean.normalise.location import parse_location
from odyssean.pipeline.stage import SourceResult, SourceStatus, fetch_source

BoardStatus = Literal["ok", "degraded", "failed", "skipped", "refused"]
UK_COUNTRY: Final = "GB"
SAMPLE_TITLES: Final = 3
MAX_TITLE_CHARS: Final = 80
CAP_REASON_PREFIX: Final = "cap of "


class BoardCheck(BaseModel):
    """The outcome of sampling one ATS board."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ats_vendor: str
    board_slug: str
    status: BoardStatus
    postings: int = 0
    uk_postings: int = 0
    reported_name: str | None = None
    sample_titles: tuple[str, ...] = ()
    reason: str | None = None

    @property
    def uk_share(self) -> float:
        return self.uk_postings / self.postings if self.postings else 0.0


class BoardVerifier(Protocol):
    """Samples one board. Implementations never raise for a bad board."""

    async def verify(self, ats_vendor: str, board_slug: str) -> BoardCheck: ...


def _refused(vendor: str, slug: str, reason: str) -> BoardCheck:
    return BoardCheck(ats_vendor=vendor, board_slug=slug, status="refused", reason=reason)


def _only_cap_reached(result: SourceResult) -> bool:
    """A full sample stops at the sample size; `fetch_source` flags that as incomplete."""
    parts = [p for p in (result.reason or "").split("; ") if p]
    return bool(parts) and all(p.startswith(CAP_REASON_PREFIX) for p in parts)


def _status(result: SourceResult) -> BoardStatus:
    if result.status is SourceStatus.DEGRADED and result.postings and _only_cap_reached(result):
        return "ok"
    return result.status.value


class SourcesCheckVerifier:
    """`BoardVerifier` on the shipped connectors and the shared HTTP client."""

    def __init__(
        self, registry: SourceRegistry, http: HttpClient, *, now: Callable[[], datetime]
    ) -> None:
        self._registry = registry
        self._http = http
        self._now = now

    async def verify(self, ats_vendor: str, board_slug: str) -> BoardCheck:
        # The `sources check` helpers live in the CLI package, whose import loads this one, so
        # they are imported here, at call time, to keep the two from importing each other.
        from odyssean.cli.sources import CHECK_SAMPLE_POSTINGS, checkable_sources

        vendor = ats_vendor.strip().lower()
        if vendor not in ATS_VENDORS:
            return _refused(vendor, board_slug, "not a declared ATS vendor")
        connector = self._registry.get_connector(vendor)
        if not isinstance(connector, AtsConnector):
            return _refused(vendor, board_slug, "no ATS connector is registered for this vendor")
        try:
            checkable_sources(self._registry, vendor)
            employer = Employer(
                employer_id=make_employer_id(board_slug, vendor, board_slug),
                name=board_slug,
                ats_vendor=vendor,
                board_slug=board_slug,
            )
        except PolicyViolation as exc:
            return _refused(vendor, board_slug, exc.message)
        except ValidationError:
            return _refused(vendor, board_slug, "not a valid board slug")
        result, postings = await fetch_source(
            connector,
            self._http,
            run_id="discover",
            employers=(employer,),
            max_postings=CHECK_SAMPLE_POSTINGS,
            now=self._now,
        )
        uk = sum(1 for p in postings if parse_location(p.location_raw).country == UK_COUNTRY)
        titles = tuple((p.title or "")[:MAX_TITLE_CHARS] for p in postings[:SAMPLE_TITLES])
        return BoardCheck(
            ats_vendor=vendor,
            board_slug=board_slug,
            status=_status(result),
            postings=len(postings),
            uk_postings=uk,
            reported_name=postings[0].company_name if postings else None,
            sample_titles=titles,
            reason=result.reason,
        )


class CountingVerifier:
    """Remembers each board's check for one run and counts the fetches that really happened."""

    def __init__(self, inner: BoardVerifier) -> None:
        self._inner = inner
        self._seen: dict[tuple[str, str], BoardCheck] = {}
        self.fetches = 0

    async def verify(self, ats_vendor: str, board_slug: str) -> BoardCheck:
        key = (ats_vendor.strip().lower(), board_slug.lower())
        if key not in self._seen:
            self.fetches += 1
            self._seen[key] = await self._inner.verify(ats_vendor, board_slug)
        return self._seen[key]
