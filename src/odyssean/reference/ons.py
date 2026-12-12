"""ONS vacancy series: context for the snapshot, fetched and cached with attribution (FR-12).

One series is used: AP2Y, "UK Vacancies (thousands) - Total" from the Labour market statistics
dataset (LMS), read from ONS's public time-series JSON. It is context ("how many vacancies the
whole UK economy has") shown next to our own counts, never mixed into them.

`fetch_ons_series` serves the cache file while it is fresh, otherwise makes one request, checks
the shape and replaces the cache atomically. If ONS cannot be reached and a cache exists, the
cached series comes back marked `stale`; if the shape changed (`ParseError`) the old cache is
kept and the error is raised, so a silent layout change is visible. The ONS contact block in the
payload (a team's published e-mail and telephone) is never kept.

Licence: Open Government Licence v3.0. Attribution text below is required wherever it is used.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from odyssean.connectors.base import FetchContext
from odyssean.connectors.fetching import get_ok, json_body
from odyssean.connectors.http.client import HttpClient, SourceClient
from odyssean.domain.errors import ParseError, RateLimited, SourceUnavailable
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

SOURCE_ID: Final = "ons_vacancies"
SERIES_ID: Final = "AP2Y"
HOST: Final = "www.ons.gov.uk"
ONS_ALLOWED_HOSTS: Final = frozenset({HOST})
SERIES_URL: Final = (
    f"https://{HOST}/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/"
    "timeseries/ap2y/lms/data"
)
ONS_CACHE_NAME: Final = "ons_ap2y.json"
DEFAULT_MAX_AGE: Final = timedelta(days=7)
ATTRIBUTION: Final = (
    "Source: Office for National Statistics, Vacancies and jobs in the UK (series AP2Y). "
    "Contains public sector information licensed under the Open Government Licence v3.0."
)

ONS_POLICY: Final = SourcePolicy(
    source_id=SOURCE_ID,
    display_name="ONS vacancy series (AP2Y)",
    tier=SourceTier.DEFAULT_ON,
    tos_url="https://www.ons.gov.uk/help/termsandconditions",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=6),
    publication=Publication.AGGREGATE_OK,
    attribution=ATTRIBUTION,
    checks_robots_txt=False,
    notes="Public JSON time series under OGL v3.0; one request per refresh, at most weekly.",
)


class OnsPoint(BaseModel):
    """One observation: `period` as ONS writes it (`2026 SEP`, `2026 Q3`, `2025`)."""

    model_config = ConfigDict(frozen=True)

    period: str
    label: str
    value: float


class OnsSeries(BaseModel):
    """The cached series with the release it came from and the attribution to show with it."""

    model_config = ConfigDict(frozen=True)

    series_id: str
    dataset_id: str
    title: str
    release_date: AwareDatetime
    next_release: str | None
    source_url: str
    fetched_at: AwareDatetime
    attribution: str
    monthly: list[OnsPoint]  # three-month rolling averages, labelled by the middle month
    quarterly: list[OnsPoint]
    annual: list[OnsPoint]
    stale: bool = False


def _points(raw: Any, name: str) -> list[OnsPoint]:
    if not isinstance(raw, list):
        raise ParseError(f"ONS series has no `{name}` list", source=SOURCE_ID)
    points: list[OnsPoint] = []
    for item in raw:
        try:
            value = float(str(item["value"]).strip())
            points.append(OnsPoint(period=item["date"], label=item.get("label", ""), value=value))
        except (KeyError, TypeError, ValueError):
            continue  # ONS leaves some observations blank
    return points


def parse_ons_series(content: bytes, *, fetched_at: datetime) -> OnsSeries:
    """Validate the ONS time-series JSON; `ParseError` if it is not the expected series."""
    try:
        payload = json.loads(content)
        description = payload["description"]
        series = OnsSeries(
            series_id=str(description["cdid"]).upper(),
            dataset_id=str(description["datasetId"]),
            title=str(description["title"]),
            release_date=datetime.fromisoformat(description["releaseDate"].replace("Z", "+00:00")),
            next_release=description.get("nextRelease") or None,
            source_url=SERIES_URL,
            fetched_at=fetched_at,
            attribution=ATTRIBUTION,
            monthly=_points(payload.get("months"), "months"),
            quarterly=_points(payload.get("quarters"), "quarters"),
            annual=_points(payload.get("years"), "years"),
        )
    except (ValueError, KeyError, TypeError, AttributeError, ValidationError) as exc:
        raise ParseError("ONS series payload not recognised", source=SOURCE_ID) from exc
    if series.series_id != SERIES_ID or not series.monthly:
        raise ParseError("ONS payload is not series AP2Y with monthly data", source=SOURCE_ID)
    return series


def load_cached_series(cache_dir: Path) -> OnsSeries | None:
    """The cached series, or None if there is none or it cannot be read."""
    try:
        return OnsSeries.model_validate_json((cache_dir / ONS_CACHE_NAME).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def write_cached_series(cache_dir: Path, series: OnsSeries) -> None:
    """Replace the cache file atomically (write a temp file, then rename)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / ONS_CACHE_NAME
    temp = target.with_suffix(".tmp")
    temp.write_text(series.model_copy(update={"stale": False}).model_dump_json(), "utf-8")
    os.replace(temp, target)


async def fetch_ons_series(
    client: SourceClient,
    cache_dir: Path,
    *,
    now: datetime,
    max_age: timedelta = DEFAULT_MAX_AGE,
) -> OnsSeries:
    """The vacancy series: fresh cache, else one request, else a stale cache, else the error."""
    cached = load_cached_series(cache_dir)
    if cached is not None and now - cached.fetched_at < max_age:
        return cached
    try:
        response = await get_ok(client, SERIES_URL)
        json_body(response, source=SOURCE_ID)  # a clear ParseError before the shape check
        series = parse_ons_series(response.content, fetched_at=now)
    except (SourceUnavailable, RateLimited):
        if cached is None:
            raise
        return cached.model_copy(update={"stale": True})
    write_cached_series(cache_dir, series)
    return series


def build_ons_client(shared: HttpClient) -> SourceClient:
    """The per-source client with the declared host."""
    return shared.for_source(
        ONS_POLICY.source_id, ONS_POLICY.rate_limit, allowed_hosts=ONS_ALLOWED_HOSTS
    )


class OnsVacanciesConnector:
    """Registry entry for the ONS series; like the sponsor register it yields no postings.

    The runner calls `fetch_ons_series` with `<data_dir>/reference` when this source is enabled.
    """

    policy = ONS_POLICY
    allowed_hosts: frozenset[str] = ONS_ALLOWED_HOSTS

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Reference sources contribute no postings."""
        postings: tuple[RawPosting, ...] = ()
        for posting in postings:
            yield posting
