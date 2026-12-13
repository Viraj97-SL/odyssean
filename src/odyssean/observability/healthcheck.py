"""Healthcheck pings, healthchecks.io style (SPEC-004 FR-17).

`<url>/start` when a run begins, `<url>` on success, `<url>/fail` on failure or degradation. The
URL is a secret (it holds the check's id): it is never logged and a failing ping is logged by
error type only, because an `httpx` error message repeats the URL. A ping never fails the run.
"""

from __future__ import annotations

import logging
from typing import Final

import httpx

logger = logging.getLogger("odyssean.observability")

PING_TIMEOUT_SECONDS: Final = 5.0  # short: a ping blocks the caller while it waits
_SCHEMES: Final = ("http://", "https://")


class HealthcheckPinger:
    """Sends pings to one check URL."""

    def __init__(self, url: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self._url = url.rstrip("/")
        self._transport = transport

    @classmethod
    def from_url(cls, url: str | None) -> HealthcheckPinger | None:
        """A pinger for a usable URL; None when unset or not http(s) (warned, URL not echoed)."""
        if not url or not url.strip():
            return None
        if not url.strip().lower().startswith(_SCHEMES):
            logger.warning("ODYSSEAN_HEALTHCHECK_URL is not an http(s) URL; pings are off")
            return None
        try:
            httpx.URL(url.strip())
        except httpx.InvalidURL:
            logger.warning("ODYSSEAN_HEALTHCHECK_URL is not a valid URL; pings are off")
            return None
        return cls(url.strip())

    def start(self, run_id: str) -> None:
        self._ping("/start", f"run {run_id} started")

    def success(self, run_id: str, status: str) -> None:
        self._ping("", f"run {run_id} {status}")

    def fail(self, run_id: str, status: str) -> None:
        self._ping("/fail", f"run {run_id} {status}")

    def _ping(self, suffix: str, body: str) -> None:
        try:
            with httpx.Client(timeout=PING_TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.post(f"{self._url}{suffix}", content=body.encode())
                response.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - httpx.InvalidURL, ssl and OS errors included
            logger.warning(
                "healthcheck ping failed",
                extra={"ping": suffix.lstrip("/") or "success", "error_type": type(exc).__name__},
            )
