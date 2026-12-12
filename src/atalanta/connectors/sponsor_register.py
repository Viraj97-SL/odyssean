"""Home Office register of licensed sponsors (FR-9, AC-9).

A reference connector: it does not yield postings, it loads the licensed-sponsor list into the
`sponsor` table, which the enrichment join (T53) reads. `refresh_register`:

1. returns at once, without any request, if the table was loaded inside the cache window;
2. reads the gov.uk publication page and finds the current CSV link (the file name carries the
   publication date, so the link changes with every update); no CSV link raises `ParseError`;
3. downloads the CSV (about 11 MB, so this source declares a larger response cap), parses and
   validates it completely, and only then replaces the table in the caller's transaction.

Nothing is written before the new table has parsed, so a layout change or a failed download
leaves the previous table in place. Rows keep the register's own text (trimmed); the normalised
name is the company key used for matching. The register lists organisations; the few sole-trader
entries are public by design and are not shown anywhere row by row (FR-37).
"""

from __future__ import annotations

import csv
import io
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from typing import Final
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Connection, delete, func, insert, select

from atalanta.connectors.base import FetchContext
from atalanta.connectors.http.client import HttpClient, SourceClient
from atalanta.domain.errors import ParseError, SourceUnavailable
from atalanta.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from atalanta.domain.raw import RawPosting
from atalanta.normalise.company import normalise_company
from atalanta.storage.tables import sponsor

SOURCE_ID: Final = "sponsor_register"
PAGE_URL: Final = "https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers"
PAGE_HOST: Final = "www.gov.uk"
CSV_HOST: Final = "assets.publishing.service.gov.uk"
DEFAULT_REFRESH_INTERVAL: Final = timedelta(days=7)
MAX_REGISTER_BYTES: Final = 32 * 1024 * 1024
HTTP_OK: Final = 200
INSERT_CHUNK: Final = 5_000
EXPECTED_COLUMNS: Final = ("Organisation Name", "Town/City", "County", "Type & Rating", "Route")
ATTRIBUTION: Final = (
    "Register of licensed sponsors: workers, UK Home Office. Contains public sector information "
    "licensed under the Open Government Licence v3.0."
)

SPONSOR_POLICY: Final = SourcePolicy(
    source_id=SOURCE_ID,
    display_name="Home Office register of licensed sponsors",
    tier=SourceTier.DEFAULT_ON,
    tos_url=PAGE_URL,
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=6),
    publication=Publication.AGGREGATE_OK,
    attribution=ATTRIBUTION,
    checks_robots_txt=True,
    notes="Open data under OGL v3.0; one page and one CSV per refresh, at most weekly.",
)


class SponsorRow(BaseModel):
    """One register line: an organisation licensed for one route."""

    model_config = ConfigDict(frozen=True)

    org_name: str
    org_name_norm: str
    town_city: str | None
    county: str | None
    type_rating: str | None
    route: str | None


class RefreshOutcome(BaseModel):
    """What `refresh_register` did: `loaded` is False when the cache window was still open."""

    model_config = ConfigDict(frozen=True)

    loaded: bool
    rows: int
    source_url: str | None = None


class _LinkCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)


def find_csv_url(page_html: str) -> str:
    """The register CSV link on the publication page; `ParseError` if there is none.

    Only https links to the gov.uk assets host that end in `.csv` count, so a changed page cannot
    point the connector at another host.
    """
    collector = _LinkCollector()
    collector.feed(page_html)
    candidates = [h for h in collector.hrefs if _is_register_csv(h)]
    if not candidates:
        raise ParseError("no CSV link found on the sponsor register page", source=SOURCE_ID)
    preferred = [h for h in candidates if "worker" in h.lower()]
    return (preferred or candidates)[0]


def _is_register_csv(href: str) -> bool:
    parts = urlsplit(href)
    return (
        parts.scheme == "https"
        and (parts.hostname or "").lower() == CSV_HOST
        and parts.path.lower().endswith(".csv")
    )


def _cell(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    return cleaned or None


def parse_register(content: bytes) -> list[SponsorRow]:
    """Parse the register CSV; `ParseError` if the columns changed or nothing usable is in it."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("the sponsor register is not UTF-8 text", source=SOURCE_ID) from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    names = tuple((n or "").strip() for n in reader.fieldnames or ())
    if names != EXPECTED_COLUMNS:
        raise ParseError(
            f"sponsor register columns changed (expected {EXPECTED_COLUMNS})", source=SOURCE_ID
        )
    reader.fieldnames = list(names)
    try:
        rows = [row for raw in reader if (row := _row(raw)) is not None]
    except csv.Error as exc:
        raise ParseError("the sponsor register is not valid CSV", source=SOURCE_ID) from exc
    if not rows:
        raise ParseError("the sponsor register has no rows", source=SOURCE_ID)
    return rows


def _row(raw: dict[str, str | None]) -> SponsorRow | None:
    name = _cell(raw.get("Organisation Name"))
    if name is None:
        return None
    return SponsorRow(
        org_name=name,
        org_name_norm=normalise_company(name),
        town_city=_cell(raw.get("Town/City")),
        county=_cell(raw.get("County")),
        type_rating=_cell(raw.get("Type & Rating")),
        route=_cell(raw.get("Route")),
    )


def last_loaded_at(conn: Connection) -> datetime | None:
    """When the table was last loaded (`register_date` holds the load time), if ever."""
    latest: datetime | None = conn.execute(select(func.max(sponsor.c.register_date))).scalar_one()
    return latest


def replace_register(conn: Connection, rows: list[SponsorRow], loaded_at: datetime) -> None:
    """Swap the whole table inside the caller's transaction (all or nothing)."""
    conn.execute(delete(sponsor))
    records = [{**row.model_dump(), "register_date": loaded_at} for row in rows]
    for start in range(0, len(records), INSERT_CHUNK):
        conn.execute(insert(sponsor), records[start : start + INSERT_CHUNK])


async def _get_ok(http: SourceClient, url: str) -> bytes:
    response = await http.get(url)
    if response.status_code != HTTP_OK:
        raise SourceUnavailable(
            f"HTTP {response.status_code} from {urlsplit(url).netloc}",
            source=SOURCE_ID,
            status_code=response.status_code,
        )
    return response.content


async def refresh_register(
    http: SourceClient,
    conn: Connection,
    *,
    now: datetime,
    max_age: timedelta = DEFAULT_REFRESH_INTERVAL,
) -> RefreshOutcome:
    """Load the register unless it was loaded within `max_age`; see the module docstring."""
    loaded = last_loaded_at(conn)
    if loaded is not None and now - loaded < max_age:
        count = conn.execute(select(func.count()).select_from(sponsor)).scalar_one()
        return RefreshOutcome(loaded=False, rows=count)
    page = (await _get_ok(http, PAGE_URL)).decode("utf-8", errors="replace")
    csv_url = find_csv_url(page)
    rows = parse_register(await _get_ok(http, csv_url))
    replace_register(conn, rows, now.astimezone(UTC))
    return RefreshOutcome(loaded=True, rows=len(rows), source_url=csv_url)


class SponsorRegisterConnector:
    """Registry entry for the sponsor register; the runner calls `refresh_register`."""

    policy = SPONSOR_POLICY
    allowed_hosts: frozenset[str] = frozenset({PAGE_HOST, CSV_HOST})

    def build_client(self, shared: HttpClient) -> SourceClient:
        return shared.for_source(
            self.policy.source_id,
            self.policy.rate_limit,
            allowed_hosts=self.allowed_hosts,
            checks_robots_txt=self.policy.checks_robots_txt,
            max_response_bytes=MAX_REGISTER_BYTES,
        )

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Reference sources contribute no postings."""
        postings: tuple[RawPosting, ...] = ()
        for posting in postings:
            yield posting
