"""Synthetic ATS boards over a mocked transport for the discovery tests: no network (NFR-9)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import httpx

from odyssean.config.settings import Settings
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry
from odyssean.connectors.shipped import build_registry

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
GREENHOUSE_HOST = "boards-api.greenhouse.io"
_BOARD_PATH = re.compile(r"^/v1/boards/(?P<slug>[^/]+)/jobs$")

LONDON = "London, UK"
NEW_YORK = "New York, NY, United States"


def greenhouse_payload(
    locations: list[str], *, title: str = "Research Engineer", company_name: str | None = None
) -> str:
    """A Greenhouse board document with one synthetic posting per location.

    A real `content=true` board states the company on each job (`company_name`); leave it out
    here to model a board that states none.
    """
    jobs: list[dict[str, Any]] = []
    for index, location in enumerate(locations):
        jobs.append(
            {
                "absolute_url": f"https://job-boards.greenhouse.test/x/jobs/{9000 + index}",
                "location": {"name": location},
                "metadata": [],
                "id": 9000 + index,
                "updated_at": "2026-12-10T15:06:58-05:00",
                "title": f"{title} {index + 1}",
                "first_published": "2026-12-03T04:14:38-05:00",
                "content": "A synthetic posting.",
                "departments": [],
                "offices": [],
                **({"company_name": company_name} if company_name else {}),
            }
        )
    return json.dumps({"jobs": jobs, "meta": {"total": len(jobs)}})


class _VirtualClock:
    """Time that moves only when the pacer sleeps, so rate limits cost no wall time."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeAts:
    """Greenhouse boards by slug; any other slug is a 404. Records every request."""

    def __init__(self, boards: Mapping[str, str]) -> None:
        self.boards = dict(boards)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        match = _BOARD_PATH.match(request.url.path)
        if request.url.host == GREENHOUSE_HOST and match and match["slug"] in self.boards:
            return httpx.Response(200, text=self.boards[match["slug"]])
        return httpx.Response(404, text="not found")

    def http(self) -> HttpClient:
        clock = _VirtualClock()
        return HttpClient(
            transport=httpx.MockTransport(self),
            max_attempts=1,
            backoff_base_seconds=0,
            clock=clock,  # rate limits still apply, on virtual time
            sleep=clock.sleep,
        )


def default_registry() -> SourceRegistry:
    return build_registry(Settings(_env_file=None), environ={})
