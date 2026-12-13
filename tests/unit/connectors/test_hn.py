"""FR-10 (AC-10), FR-15, T-17: Hacker News "Who is hiring?" connector, on synthetic fixtures."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, insert, select

from conftest import FakeTime
from odyssean.connectors.base import FetchContext
from odyssean.connectors.hn import HN_POLICY, HnConnector, parse_header, pick_threads
from odyssean.connectors.http.client import HttpClient
from odyssean.domain.errors import ParseError
from odyssean.domain.policy import Publication, SourceTier
from odyssean.domain.raw import RawPosting
from odyssean.normalise.store import normalise_postings
from odyssean.storage.tables import job, metadata, raw_posting, run

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "hn"
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
THREAD_ID = "50716606"
HANDLES = ("example_poster_1", "example_poster_2", "example_poster_3")


def _json(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return loaded


def _handler(search: dict[str, Any], thread: dict[str, Any], seen: list[str]) -> Any:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path.endswith("/search_by_date"):
            return httpx.Response(200, json=search)
        if request.url.path == f"/api/v1/items/{THREAD_ID}":
            return httpx.Response(200, json=thread)
        return httpx.Response(404)

    return handle


async def _run(
    *,
    search: dict[str, Any] | None = None,
    thread: dict[str, Any] | None = None,
    max_postings: int | None = None,
    fake: FakeTime | None = None,
) -> tuple[list[RawPosting], FetchContext, list[str]]:
    seen: list[str] = []
    transport = httpx.MockTransport(
        _handler(
            search or _json("search_whoishiring.json"),
            thread or _json("thread_items.json"),
            seen,
        )
    )
    fake = fake or FakeTime()
    shared = HttpClient(
        transport=transport,
        max_attempts=1,
        backoff_base_seconds=0,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    connector = HnConnector()
    ctx = FetchContext(
        http=connector.build_client(shared), run_id="r1", now=lambda: NOW, max_postings=max_postings
    )
    return [p async for p in connector.fetch(ctx)], ctx, seen


def test_pick_threads_takes_only_who_is_hiring() -> None:
    hits = _json("search_whoishiring.json")["hits"]
    assert [h["objectID"] for h in pick_threads(hits, limit=3)] == [THREAD_ID, "50338728"]
    assert [h["objectID"] for h in pick_threads(hits, limit=1)] == [THREAD_ID]


def test_parse_header_splits_company_role_location() -> None:
    header = parse_header(
        "Lumenfield | Senior Software Engineer | London, UK | HYBRID |<p>More text"
    )
    assert (header.company, header.title) == ("Lumenfield", "Senior Software Engineer")
    assert header.location == "London, UK"


def test_parse_header_survives_html_and_entities() -> None:
    text = (
        'ACME | <a href="https:&#x2F;&#x2F;a.example">Data Engineer</a> '
        "| Remote (UK) &amp; Leeds<p>x"
    )
    header = parse_header(text)
    assert header.title == "Data Engineer"
    assert header.location == "Remote (UK) & Leeds"


def test_parse_header_free_text_has_no_structure() -> None:
    header = parse_header("We are hiring engineers in London, come and join us")
    assert header.company is None
    assert header.is_uk is True


async def test_yields_uk_top_level_comments_only() -> None:
    """FR-10: non-UK comments are not yielded; replies are never read."""
    postings, ctx, seen = await _run()
    assert [p.company_name for p in postings] == ["Lumenfield", "Tern Aerial"]
    first = postings[0]
    assert first.source == "hn_whos_hiring"
    assert first.source_url == "https://news.ycombinator.com/item?id=50716901"
    assert first.title == "Senior Software Engineer"
    assert first.location_raw == "London, UK"
    assert first.posted_at_raw == "2026-12-01T16:24:49.000Z"
    assert ctx.stats.complete is True
    assert len([u for u in seen if "items" in u]) == 1


async def test_emails_and_handles_stripped() -> None:
    """AC-10: no email, poster handle or contact name survives in the yielded postings."""
    postings, _, _ = await _run()
    blob = json.dumps([p.model_dump(mode="json") for p in postings])
    for secret in (*HANDLES, "jobs@example.com", "Jane Doe", "7946 0000"):
        assert secret not in blob, secret
    assert "author" not in postings[0].payload


async def test_emails_and_handles_stripped_from_storage(db_engine: Engine) -> None:
    """AC-10: after the normaliser and storage, neither appears in raw or clean tables."""
    postings, _, _ = await _run()
    metadata.create_all(db_engine)
    with db_engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="running"))
        counts = normalise_postings(
            conn, "r1", postings, description_max_chars=15_000, raw_retention_days=90
        )
    assert counts.normalised == 2
    with db_engine.connect() as conn:
        dump = "".join(
            str(dict(row))
            for table in (raw_posting, job)
            for row in conn.execute(select(table)).mappings()
        )
    for secret in (*HANDLES, "jobs@example.com", "Jane Doe"):
        assert secret not in dump, secret


async def test_cap_marks_the_fetch_incomplete() -> None:
    postings, ctx, _ = await _run(max_postings=1)
    assert len(postings) == 1
    assert ctx.stats.complete is False


async def test_no_who_is_hiring_thread_is_a_parse_error() -> None:
    search = {"hits": [{"objectID": "1", "title": "Ask HN: Who wants to be hired? (May 2026)"}]}
    with pytest.raises(ParseError, match="thread"):
        await _run(search=search)


async def test_empty_thread_marks_incomplete() -> None:
    thread = {**_json("thread_items.json"), "children": []}
    postings, ctx, _ = await _run(thread=thread)
    assert postings == []
    assert ctx.stats.complete is False


def test_policy() -> None:
    """FR-10, ADR-0002: default-on, non-commercial publication, attribution, declared host."""
    assert HN_POLICY.tier is SourceTier.DEFAULT_ON
    assert HN_POLICY.publication is Publication.AGGREGATE_NONCOMMERCIAL
    assert "Hacker News" in HN_POLICY.attribution
    assert HnConnector.allowed_hosts == frozenset({"hn.algolia.com"})
