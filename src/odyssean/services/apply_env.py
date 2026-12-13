"""The collaborators `odyssean.services.apply` needs from outside (A55): browser, form schema and
posting page.

`ApplyEnvironment` is the one seam between the service and the world. Production builds it with
`production_environment`: the real `PlaywrightOpener` (a visible browser on a throwaway profile),
the exact-host allowlist from the config file, the public Greenhouse questions API, and a
read-only GET for the posting page. A test builds its own pointing at the localhost mock ATS. No
CLI flag or environment variable can swap any of it, so the allowlist and the headed-browser rule
cannot be loosened from the command line (FR-1, FR-3, FR-8).

Lever and Ashby publish no public schema API, so `schema_loader` returns `None` for them and the
caller falls back to the manual link with a clear message (A50 follow-up).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Final
from urllib.parse import urlsplit

from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.adapters.registry import AdapterRegistry, default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.http import make_apply_http_client
from odyssean.apply.models import FormSchema
from odyssean.apply.open import BrowserOpener, BrowserSession
from odyssean.apply.plan import SchemaLoader
from odyssean.apply.preconditions import PostingFetcher, PostingPage
from odyssean.apply.schema.greenhouse_api import fetch_greenhouse_schema, greenhouse_source_client
from odyssean.apply.settings import ApplySettings
from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.domain.policy import RateLimit

SchemaLoaderFactory = Callable[[AtsAdapter, str], SchemaLoader | None]
Tick = Callable[[], None]
# Holds the browser open until the user is done. It calls `tick` now and then (and once more at
# the end) so the tool can observe, never act on, the page the user is looking at (A37).
WaitForUser = Callable[[BrowserSession, Tick], None]

POSTING_SOURCE_ID: Final = "apply_posting"
POSTING_RATE: Final = RateLimit(requests_per_minute=30)
MAX_POSTING_CHARS: Final = 20_000
GONE_STATUSES: Final = frozenset({404, 410})
GONE_TEXT: Final = "This job is no longer available: the position is closed."
PROFILES_DIRNAME: Final = "apply_profiles"


@dataclass(frozen=True)
class ApplyEnvironment:
    registry: AdapterRegistry
    allowlist: Allowlist
    opener: BrowserOpener
    schema_loader: SchemaLoaderFactory
    fetch_posting: PostingFetcher
    wait_for_user: WaitForUser
    harness_headless: bool = False  # only a localhost test harness sets this (FR-3)


class _TextExtractor(HTMLParser):
    """Visible text and the title of a page; scripts and styles are dropped."""

    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self._parts: list[str] = []
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._skip += tag in {"script", "style"}
        self._in_title = tag == "title"

    def handle_endtag(self, tag: str) -> None:
        self._skip = max(0, self._skip - (tag in {"script", "style"}))
        self._in_title = self._in_title and tag != "title"

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self._parts.append(data)

    @property
    def text(self) -> str:
        return " ".join(" ".join(self._parts).split())


def posting_from_html(html: str) -> PostingPage:
    """The title and visible text of a posting page, capped."""
    extractor = _TextExtractor()
    extractor.feed(html)
    return PostingPage(" ".join(extractor.title.split()), extractor.text[:MAX_POSTING_CHARS])


def read_only_posting_fetcher() -> PostingFetcher:
    """A fetcher that GETs the apply URL through the shared client over the read-only transport."""

    async def fetch(url: str) -> PostingPage:
        host = urlsplit(url).hostname or ""
        http = make_apply_http_client()
        try:
            client = http.for_source(POSTING_SOURCE_ID, POSTING_RATE, allowed_hosts={host})
            response = await client.get(url)
        finally:
            await http.aclose()
        if response.status_code in GONE_STATUSES:
            return PostingPage("Job closed", GONE_TEXT)
        return posting_from_html(response.text)

    return fetch


def greenhouse_schema_loader(adapter: AtsAdapter, url: str) -> SchemaLoader | None:
    """The public questions API for Greenhouse; `None` for ATSs with no public schema (manual)."""
    if adapter.name != "greenhouse":
        return None
    ids = GreenhouseAdapter().parse_application_url(url)
    if ids is None:
        return None
    board, job_id = ids

    async def load() -> FormSchema:
        http = make_apply_http_client()
        try:
            return await fetch_greenhouse_schema(greenhouse_source_client(http), board, job_id)
        finally:
            await http.aclose()

    return load


def production_environment(
    settings: Settings, apply_settings: ApplySettings, *, wait_for_user: WaitForUser
) -> ApplyEnvironment:
    """The real collaborators; needs the `apply` extra for the browser."""
    try:
        from odyssean.apply.browser import PlaywrightOpener
        from odyssean.apply.profile_dir import ProfileFactory
    except ImportError as error:
        raise ConfigurationError(
            "the browser layer is not installed; install the `apply` extra and run "
            "`playwright install chromium`"
        ) from error
    return ApplyEnvironment(
        registry=default_registry(),
        allowlist=Allowlist(apply_settings.allowlist),
        opener=PlaywrightOpener(ProfileFactory(settings.data_dir / PROFILES_DIRNAME)),
        schema_loader=greenhouse_schema_loader,
        fetch_posting=read_only_posting_fetcher(),
        wait_for_user=wait_for_user,
    )
