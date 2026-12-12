"""Reference-data refresh run by the runner (FR-9, FR-12, PLAN-001 section 12 items 27, 31).

The sponsor register and the ONS vacancy series are reference sources: they yield no postings.
When enabled (and selected for the run) the runner refreshes them here: the register inside a
stage-style transaction, the ONS series into `<data_dir>/reference`. A failure is recorded as the
source's result and never stops the run; the previous table or cache stays in place.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry
from odyssean.connectors.sponsor_register import SOURCE_ID as SPONSOR_ID
from odyssean.connectors.sponsor_register import SponsorRegisterConnector, refresh_register
from odyssean.domain.errors import ConnectorError
from odyssean.pipeline.stage import UNEXPECTED_ERROR_REASON, SourceResult, SourceStatus
from odyssean.reference.ons import SOURCE_ID as ONS_ID
from odyssean.reference.ons import build_ons_client, fetch_ons_series
from odyssean.storage.runs import RunHandle

logger = logging.getLogger("odyssean.pipeline")
REFERENCE_IDS: Final = (SPONSOR_ID, ONS_ID)


def _failure(source_id: str, exc: Exception) -> SourceResult:
    if isinstance(exc, ConnectorError):
        reason = f"{type(exc).__name__}: {exc.message}"
    else:
        reason = UNEXPECTED_ERROR_REASON.format(error_type=type(exc).__name__)
    logger.warning(
        "reference refresh failed", extra={"source": source_id, "error_type": type(exc).__name__}
    )
    return SourceResult(source_id, SourceStatus.FAILED, reason, type(exc).__name__, complete=False)


async def _refresh_sponsors(
    handle: RunHandle, registry: SourceRegistry, http: HttpClient, now: datetime
) -> SourceResult:
    connector = registry.get_connector(SPONSOR_ID)
    if not isinstance(connector, SponsorRegisterConnector):
        raise TypeError("sponsor_register has no SponsorRegisterConnector")
    client = connector.build_client(http)
    with handle.transaction() as conn:
        outcome = await refresh_register(client, conn, now=now)
    return SourceResult(SPONSOR_ID, SourceStatus.OK, postings=0, pages=int(outcome.loaded))


async def _refresh_ons(http: HttpClient, directory: Path, now: datetime) -> SourceResult:
    series = await fetch_ons_series(build_ons_client(http), directory, now=now)
    if series.stale:
        return SourceResult(
            ONS_ID,
            SourceStatus.DEGRADED,
            "ONS unreachable; serving the cached series",
            complete=False,
        )
    return SourceResult(ONS_ID, SourceStatus.OK)


async def refresh_reference(
    handle: RunHandle,
    registry: SourceRegistry,
    http: HttpClient,
    source_ids: Sequence[str],
    *,
    reference_dir: Path,
    now: Callable[[], datetime],
) -> dict[str, SourceResult]:
    """Refresh each enabled reference source in `source_ids`; results replace the fetch results."""
    results: dict[str, SourceResult] = {}
    for source_id in REFERENCE_IDS:
        if source_id not in source_ids:
            continue
        try:
            if source_id == SPONSOR_ID:
                results[source_id] = await _refresh_sponsors(handle, registry, http, now())
            else:
                results[source_id] = await _refresh_ons(http, reference_dir, now())
        except Exception as exc:  # noqa: BLE001 - isolation boundary: reference data is optional
            results[source_id] = _failure(source_id, exc)
    return results
