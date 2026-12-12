"""FR-13, FR-14, FR-4 (AC-13): the opt-in Adzuna and Reed connectors, on synthetic fixtures."""

import base64
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from odyssean.config.settings import Settings, redacted_config
from odyssean.connectors.adzuna import AdzunaConnector
from odyssean.connectors.base import FetchContext
from odyssean.connectors.catalogue import default_registry
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.opt_in import register_opt_in_connectors
from odyssean.connectors.reed import ReedConnector
from odyssean.connectors.registry import SourceState
from odyssean.connectors.search_api import SEARCH_QUERIES, SearchApiConnector
from odyssean.domain.errors import ParseError, PolicyViolation, SourceUnavailable
from odyssean.domain.policy import Publication, SourceTier
from odyssean.domain.raw import RawPosting

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "aggregators"
ADZUNA_PAGE = json.loads((FIXTURES / "adzuna" / "search_page1.json").read_text(encoding="utf-8"))
REED_PAGE = json.loads((FIXTURES / "reed" / "search.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
ADZUNA_KEYS = {"app_id": "id-SECRET-1", "app_key": "key-SECRET-2"}
REED_KEY = "reed-SECRET-3"


def _adzuna() -> AdzunaConnector:
    return AdzunaConnector(SecretStr(ADZUNA_KEYS["app_id"]), SecretStr(ADZUNA_KEYS["app_key"]))


def _reed() -> ReedConnector:
    return ReedConnector(SecretStr(REED_KEY))


class _FakeTime:
    """Pacing runs on a fake clock, so rate-limit waits cost no real time."""

    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _ctx(connector: SearchApiConnector, handler: Any, **kwargs: Any) -> FetchContext:
    fake = _FakeTime()
    shared = HttpClient(
        transport=httpx.MockTransport(handler),
        max_attempts=1,
        backoff_base_seconds=0,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    return FetchContext(
        http=connector.build_client(shared), run_id="run-1", now=lambda: NOW, **kwargs
    )


async def _collect(connector: SearchApiConnector, ctx: FetchContext) -> list[RawPosting]:
    return [posting async for posting in connector.fetch(ctx)]


def _json(body: object) -> httpx.Response:
    return httpx.Response(200, json=body)


@pytest.mark.parametrize("connector", [AdzunaConnector(), ReedConnector()])
async def test_skipped_without_key(connector: SearchApiConnector) -> None:
    """AC-13: no key means no request, no postings, and a stated reason."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _json({})

    ctx = _ctx(connector, handler)
    assert await _collect(connector, ctx) == []
    assert calls == []
    assert ctx.stats.complete is False
    assert "not configured" in ctx.stats.incomplete_reasons[0]


def test_blank_key_counts_as_unset() -> None:
    assert not AdzunaConnector(SecretStr("  "), SecretStr("x")).is_configured()
    assert not AdzunaConnector(SecretStr("x"), None).is_configured()
    assert not ReedConnector(SecretStr("")).is_configured()


def test_policy_is_opt_in_noncommercial_with_attribution() -> None:
    """AC-13, ADR-0002: publication is aggregate_noncommercial, with attribution text."""
    for connector, name in ((AdzunaConnector(), "Adzuna"), (ReedConnector(), "Reed")):
        policy = connector.policy
        assert policy.tier is SourceTier.OPT_IN
        assert policy.publication is Publication.AGGREGATE_NONCOMMERCIAL
        assert name in policy.attribution
        assert policy.requires_credentials
        assert not policy.checks_robots_txt


def test_registry_shows_needs_credentials_until_keys_are_set() -> None:
    """AC-13: enabled but keyless is `needs_credentials`; with keys it is `enabled`."""
    keyless = default_registry(environ={})
    register_opt_in_connectors(keyless, Settings(_env_file=None))
    assert keyless.state("adzuna") is SourceState.DISABLED  # opt-in: off until enabled
    keyless.enable("adzuna")
    assert keyless.state("adzuna") is SourceState.NEEDS_CREDENTIALS
    environ = {
        "ODYSSEAN_SOURCES_ADZUNA_APP_ID": "a",
        "ODYSSEAN_SOURCES_ADZUNA_APP_KEY": "b",
        "ODYSSEAN_SOURCES_REED_API_KEY": "c",
    }
    keyed = default_registry(environ=environ, enabled=["adzuna", "reed"])
    register_opt_in_connectors(keyed, Settings(_env_file=None))
    assert keyed.enabled_ids() == ["adzuna", "reed"]


def test_queries_target_ai_ml_roles_only() -> None:
    """SPEC-001 T81: AI/ML phrases only; data engineer and data analyst are dropped."""
    required = {
        "machine learning engineer", "data scientist", "AI engineer", "MLOps engineer",
        "research scientist machine learning", "LLM engineer", "generative AI engineer",
        "applied scientist", "NLP engineer", "computer vision engineer", "AI research engineer",
    }  # fmt: skip
    assert required <= set(SEARCH_QUERIES)
    assert not {"data engineer", "data analyst"} & set(SEARCH_QUERIES)
    assert len(set(SEARCH_QUERIES)) == len(SEARCH_QUERIES)


def test_page_caps_stay_within_the_declared_daily_quota() -> None:
    """One run's requests (queries x pages) must fit the policy's daily quota."""
    for connector in (AdzunaConnector, ReedConnector):
        quota = connector.policy.rate_limit.daily_quota
        assert quota is not None
        assert len(SEARCH_QUERIES) * connector.max_pages <= quota // 2


def test_keys_are_secret_in_settings_and_connector() -> None:
    settings = Settings(_env_file=None, sources={"reed_api_key": "reed-SECRET-3"})
    assert "SECRET" not in json.dumps(redacted_config(settings))
    assert "SECRET" not in repr(settings)
    assert "SECRET" not in repr(ReedConnector.from_settings(settings).__dict__)


async def test_adzuna_maps_fields_and_declared_host_only() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json(ADZUNA_PAGE)

    connector = _adzuna()
    ctx = _ctx(connector, handler)
    postings = await _collect(connector, ctx)
    assert len(seen) == len(SEARCH_QUERIES)  # one request per role family, page 1 only
    assert {r.url.host for r in seen} == {"api.adzuna.com"}
    assert {r.url.params["what"] for r in seen} == set(SEARCH_QUERIES)
    assert {r.url.params["app_id"] for r in seen} == {ADZUNA_KEYS["app_id"]}
    assert [p.source_job_id for p in postings] == ["9000001", "9000002", "9000003"]  # deduped
    first = postings[0]
    assert first.source == "adzuna"
    assert first.company_name == "Example Analytics Ltd"
    assert first.location_raw == "London, South East England"
    assert first.employment_type_raw == "full_time permanent"
    assert (first.salary_min, first.salary_max) == (Decimal("70000"), Decimal("90000"))
    assert (first.salary_currency, first.salary_period_raw) == ("GBP", "year")
    assert first.payload["category"]["tag"] == "it-jobs"
    assert ctx.stats.complete is False  # a search window is never the whole source


async def test_adzuna_predicted_salary_is_not_advertised_pay() -> None:
    connector = _adzuna()
    ctx = _ctx(connector, lambda r: _json(ADZUNA_PAGE))
    predicted = (await _collect(connector, ctx))[1]
    assert predicted.salary_min is None
    assert predicted.salary_currency is None
    assert predicted.payload["salary_min"] == 55000.0  # kept for provenance


async def test_adzuna_pages_until_a_short_page() -> None:
    pages: list[str] = []
    full = {"results": [{"id": str(n), "title": "t"} for n in range(50)]}

    def handler(request: httpx.Request) -> httpx.Response:
        pages.append(request.url.path.rsplit("/", 1)[-1])
        return _json(full if request.url.path.endswith("/1") else {"results": []})

    connector = _adzuna()
    await _collect(connector, _ctx(connector, handler))
    assert pages[:2] == ["1", "2"]


async def test_cap_stops_the_fetch_and_marks_incomplete() -> None:
    connector = _adzuna()
    ctx = _ctx(connector, lambda r: _json(ADZUNA_PAGE), max_postings=2)
    assert len(await _collect(connector, ctx)) == 2
    assert any("cap of 2" in reason for reason in ctx.stats.incomplete_reasons)


async def test_malformed_result_is_skipped_not_fatal() -> None:
    body = {"results": [{"title": "no id"}, {"id": "1", "title": "ok"}, "junk"]}
    connector = _adzuna()
    postings = await _collect(connector, _ctx(connector, lambda r: _json(body)))
    assert [p.source_job_id for p in postings] == ["1"]


async def test_wrong_response_shape_raises_parse_error() -> None:
    connector = _adzuna()
    with pytest.raises(ParseError):
        await _collect(connector, _ctx(connector, lambda r: _json({"error": "x"})))
    with pytest.raises(ParseError):
        await _collect(connector, _ctx(connector, lambda r: httpx.Response(200, text="<html>")))


async def test_unexpected_status_raises_typed_error() -> None:
    connector = _reed()
    with pytest.raises(SourceUnavailable) as caught:
        await _collect(connector, _ctx(connector, lambda r: httpx.Response(404)))
    assert caught.value.status_code == 404


async def test_auth_failure_stops_without_retry() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(401)

    connector = _reed()
    with pytest.raises(SourceUnavailable):
        await _collect(connector, _ctx(connector, handler))
    assert len(calls) == 1


async def test_reed_maps_fields_and_uses_basic_auth() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json(REED_PAGE)

    connector = _reed()
    ctx = _ctx(connector, handler)
    postings = await _collect(connector, ctx)
    expected = "Basic " + base64.b64encode(f"{REED_KEY}:".encode()).decode()
    assert {r.headers["Authorization"] for r in seen} == {expected}
    assert {r.url.host for r in seen} == {"www.reed.co.uk"}
    assert [p.source_job_id for p in postings] == ["8000001", "8000002", "8000003"]
    first, hidden, external = postings
    assert first.posted_at_raw == "2026-12-09"  # dd/mm/yyyy converted to ISO
    assert (first.salary_min, first.salary_max, first.salary_currency) == (
        Decimal("65000"),
        Decimal("80000"),
        "GBP",
    )
    assert first.salary_period_raw is None  # not stated by the API; not guessed
    assert hidden.salary_min is None
    assert hidden.salary_currency is None
    assert external.apply_url == "https://careers.example.com/apply/ai-engineer"
    assert external.location_raw == "Remote, UK"
    assert first.workplace_type_raw is None  # left to enrichment


async def test_reed_unparseable_date_is_kept_raw() -> None:
    body = {"results": [{"jobId": 1, "date": "yesterday"}]}
    connector = _reed()
    postings = await _collect(connector, _ctx(connector, lambda r: _json(body)))
    assert postings[0].posted_at_raw == "yesterday"


async def test_undeclared_host_is_refused() -> None:
    """T-25: a connector pointed at another host is stopped by the shared client."""

    class Rogue(ReedConnector):
        def request_for(self, query: str, page: int) -> tuple[str, dict[str, str], dict[str, str]]:
            return "https://evil.example.com/x", {}, {}

    connector = Rogue(SecretStr("k"))
    with pytest.raises(PolicyViolation):
        await _collect(connector, _ctx(connector, lambda r: _json({})))


def test_adzuna_sends_no_where_filter() -> None:
    """FR-13: `gb` is UK-only already; `where=United Kingdom` matched no jobs (0 results)."""
    connector = AdzunaConnector(SecretStr("id"), SecretStr("key"))
    _, params, _ = connector.request_for("data scientist", 1)
    assert "where" not in params
