"""Hacker News "Ask HN: Who is hiring?" connector (FR-10, AC-10).

Uses the public HN Search API by Algolia (JSON, no key): one search request finds the latest
monthly threads posted by the `whoishiring` account, one request per thread returns the whole
comment tree. Only top-level comments are postings; replies are never read. A comment is kept
when its header line (the part before the first paragraph, by convention
`Company | Role | Location | ...`) names a UK place, because the weekly snapshot is UK-focused.

Privacy (FR-15, T-17): posters are private individuals, so the poster handle (`author`) is never
stored. Each posting goes through `strip_raw_posting` before it is yielded, with the handle
passed as a contact field so it is also removed from the text, and the field is then dropped.
Emails, phone numbers, profile URLs and contact names are removed by the same strip.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from atalanta.connectors.base import FetchContext
from atalanta.connectors.fetching import get_ok, json_body
from atalanta.connectors.http.client import HttpClient, SourceClient
from atalanta.domain.errors import ParseError
from atalanta.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from atalanta.domain.raw import RawPosting
from atalanta.pii.posting import strip_raw_posting

SOURCE_ID: Final = "hn_whos_hiring"
API_HOST: Final = "hn.algolia.com"
SEARCH_URL: Final = f"https://{API_HOST}/api/v1/search_by_date"
ITEM_URL: Final = f"https://{API_HOST}/api/v1/items/{{thread_id}}"
ITEM_PAGE: Final = "https://news.ycombinator.com/item?id={item_id}"
SEARCH_PARAMS: Final = {"tags": "story,author_whoishiring", "hitsPerPage": "12"}
THREAD_TITLE: Final = re.compile(r"^ask hn: who is hiring\?", re.IGNORECASE)
ITEM_ID: Final = re.compile(r"^\d{1,12}$")
MAX_COMMENT_CHARS: Final = 20_000
MAX_HEADER_CHARS: Final = 400
DEFAULT_THREADS: Final = 1

_UK: Final = re.compile(
    r"\b(?:UK|U\.K\.|United Kingdom|Britain|England|Scotland|Wales|Northern Ireland|London"
    r"|Manchester|Edinburgh|Glasgow|Bristol|Leeds|Birmingham|Belfast|Cardiff|Brighton"
    r"|Sheffield|Liverpool)\b",
    re.IGNORECASE,
)
_PLACE_OR_MODE: Final = re.compile(r"\b(?:remote|onsite|on-site|hybrid)\b", re.IGNORECASE)
_NOT_A_ROLE: Final = re.compile(
    r"^(?:remote|onsite|on-site|hybrid|full[- ]?time|part[- ]?time|contract|visa|"
    r"https?://\S+|www\.\S+)\b",
    re.IGNORECASE,
)
_TAG: Final = re.compile(r"<[^>]{0,500}>")

HN_POLICY: Final = SourcePolicy(
    source_id=SOURCE_ID,
    display_name='Hacker News "Who is hiring?"',
    tier=SourceTier.DEFAULT_ON,
    tos_url="https://www.ycombinator.com/legal/",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=10),
    publication=Publication.AGGREGATE_NONCOMMERCIAL,
    attribution=(
        'Job posts from Hacker News "Ask HN: Who is hiring?" threads, via the HN Search API '
        "by Algolia. Posts belong to their authors; only aggregates are published."
    ),
    checks_robots_txt=False,
    notes="JSON API, not scraped HTML. Poster handles are never stored (FR-15).",
)


@dataclass(frozen=True)
class HnHeader:
    """What the first line of a comment says, best effort."""

    company: str | None
    title: str | None
    location: str | None
    is_uk: bool


def _header_block(text: str) -> str:
    first = re.split(r"<p>|<br\s*/?>|\n", text, maxsplit=1)[0]
    plain = html.unescape(_TAG.sub(" ", first))
    return " ".join(plain.split())[:MAX_HEADER_CHARS]


def parse_header(text: str) -> HnHeader:
    """Split `Company | Role | Location | ...`; free-text headers give no structure."""
    block = _header_block(text)
    is_uk = _UK.search(block) is not None
    segments = [s.strip() for s in block.split("|") if s.strip()]
    if len(segments) < 3:
        return HnHeader(None, None, None, is_uk)
    rest = segments[1:]
    location = next((s for s in rest if _UK.search(s) or _PLACE_OR_MODE.search(s)), None)
    title = next((s for s in rest if s != location and not _NOT_A_ROLE.match(s)), None)
    return HnHeader(segments[0], title, location, is_uk)


def pick_threads(hits: list[dict[str, Any]], *, limit: int) -> list[dict[str, Any]]:
    """The newest "Who is hiring?" threads (not "Who wants to be hired?"), search order."""
    threads = [
        h
        for h in hits
        if isinstance(h.get("title"), str)
        and THREAD_TITLE.match(h["title"])
        and ITEM_ID.match(str(h.get("objectID", "")))
    ]
    return threads[:limit]


class HnConnector:
    """Fetches the latest "Who is hiring?" thread(s) and yields UK top-level comments."""

    policy = HN_POLICY
    allowed_hosts: frozenset[str] = frozenset({API_HOST})

    def __init__(self, *, threads: int = DEFAULT_THREADS) -> None:
        self._threads = threads

    def build_client(self, shared: HttpClient) -> SourceClient:
        return shared.for_source(
            self.policy.source_id,
            self.policy.rate_limit,
            allowed_hosts=self.allowed_hosts,
            checks_robots_txt=self.policy.checks_robots_txt,
        )

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        response = await get_ok(ctx.http, SEARCH_URL, params=SEARCH_PARAMS)
        hits = json_body(response, source=SOURCE_ID).get("hits", [])
        threads = pick_threads(hits, limit=self._threads)
        if not threads:
            raise ParseError('no "Who is hiring?" thread in the search results', source=SOURCE_ID)
        ctx.stats.pages_fetched += 1
        for hit in threads:
            thread_id = str(hit["objectID"])
            thread = await self._thread(ctx, thread_id)
            comments = thread.get("children") or []
            if not comments:
                ctx.stats.mark_incomplete(f"thread {thread_id} has no comments")
            for comment in comments:
                posting = self._posting(ctx, thread_id, comment)
                if posting is None:
                    continue
                if ctx.cap_reached():
                    ctx.stats.mark_incomplete(f"cap of {ctx.max_postings} postings reached")
                    return
                ctx.stats.postings_yielded += 1
                yield posting

    async def _thread(self, ctx: FetchContext, thread_id: str) -> dict[str, Any]:
        response = await get_ok(ctx.http, ITEM_URL.format(thread_id=thread_id))
        ctx.stats.pages_fetched += 1
        thread = json_body(response, source=SOURCE_ID)
        if not isinstance(thread, dict):
            raise ParseError("thread payload is not an object", source=SOURCE_ID)
        return thread

    def _posting(
        self, ctx: FetchContext, thread_id: str, comment: dict[str, Any]
    ) -> RawPosting | None:
        text = comment.get("text")
        comment_id = comment.get("id")
        if not isinstance(text, str) or not text.strip() or comment_id is None:
            return None  # deleted or dead
        text = text[:MAX_COMMENT_CHARS]
        header = parse_header(text)
        if not header.is_uk:
            return None
        posting = RawPosting(
            source=SOURCE_ID,
            source_job_id=str(comment_id),
            fetched_at=ctx.now(),
            run_id=ctx.run_id,
            source_url=ITEM_PAGE.format(item_id=comment_id),
            title=header.title,
            company_name=header.company,
            location_raw=header.location,
            description=text,
            posted_at_raw=comment.get("created_at"),
            payload={
                "author": comment.get("author"),  # only so strip B can remove it from the text
                "hn_thread_id": thread_id,
            },
        )
        stripped = strip_raw_posting(posting).posting
        payload = {k: v for k, v in stripped.payload.items() if k != "author"}
        return stripped.model_copy(update={"payload": payload})
