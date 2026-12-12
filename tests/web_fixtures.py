"""A recorded web for CLI tests: Greenhouse, Hacker News, the sponsor register and ONS.

Every other host answers 404, so a source that is not served shows up as a failure, and nothing
can reach the network (pytest-socket blocks it too).
"""

from __future__ import annotations

from pathlib import Path

import httpx

from conftest import FakeTime
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.sponsor_register import PAGE_URL

FIXTURES = Path(__file__).resolve().parent / "fixtures"
HN_THREAD_ID = "50716606"
SPONSOR_CSV_PATH_SUFFIX = ".csv"


def _read(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class RecordedWeb:
    """Records requests and serves the committed fixtures."""

    def __init__(self, *, broken_hosts: frozenset[str] = frozenset()) -> None:
        self.requests: list[str] = []
        self.broken_hosts = broken_hosts  # these hosts answer 503

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        host, path = request.url.host, request.url.path
        if path == "/robots.txt":
            return httpx.Response(404)
        if host in self.broken_hosts:
            return httpx.Response(503)
        if host.endswith(".jobs.personio.de"):
            return httpx.Response(200, content=_read("ats/personio/feed_en.xml"))
        if host == "boards-api.greenhouse.io":
            return httpx.Response(200, content=_read("ats/greenhouse/board_jobs.json"))
        if host == "hn.algolia.com":
            return self._hn(path)
        if str(request.url) == PAGE_URL:
            return httpx.Response(200, content=_read("sponsor_register/publication_page.html"))
        if path.endswith(SPONSOR_CSV_PATH_SUFFIX):
            return httpx.Response(200, content=_read("sponsor_register/register_sample.csv"))
        if host == "www.ons.gov.uk":
            return httpx.Response(200, content=_read("ons/ap2y_lms.json"))
        return httpx.Response(404)

    @staticmethod
    def _hn(path: str) -> httpx.Response:
        if path.endswith("/search_by_date"):
            return httpx.Response(200, content=_read("hn/search_whoishiring.json"))
        if path == f"/api/v1/items/{HN_THREAD_ID}":
            return httpx.Response(200, content=_read("hn/thread_items.json"))
        return httpx.Response(404)

    def client(self, fake_time: FakeTime) -> HttpClient:
        """A client on this web whose declared rate limits cost no real time."""
        return HttpClient(
            transport=httpx.MockTransport(self.handler),
            max_attempts=1,
            backoff_base_seconds=0,
            clock=fake_time.clock,
            sleep=fake_time.sleep,
        )
