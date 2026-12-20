"""SPEC-006 FR-22: discovery queries follow the role scope."""

from collections.abc import Callable

import httpx
import pytest
from pydantic import SecretStr

from conftest import FakeTime
from odyssean.config.settings import Settings
from odyssean.connectors.adzuna import AdzunaConnector
from odyssean.connectors.base import FetchContext
from odyssean.connectors.dwp import DEFAULT_QUERIES, DwpConnector
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.queries import (
    AI_ML_SEARCH_QUERIES,
    DWP_AI_ML_QUERIES,
    DWP_IT_QUERIES,
    IT_ONLY_SEARCH_QUERIES,
    IT_SEARCH_QUERIES,
    dwp_queries,
    search_queries,
)
from odyssean.connectors.reed import ReedConnector
from odyssean.connectors.search_api import SEARCH_QUERIES, SearchApiConnector
from odyssean.connectors.shipped import build_registry
from odyssean.domain.role_scope import RoleScope

IT_PHRASES = (
    "software engineer", "software developer", "network engineer", "IT support",
    "IT technician", "QA engineer", "test engineer", "DevOps engineer",
    "site reliability engineer", "cloud engineer", "security engineer",
    "database administrator", "systems administrator", "solutions architect",
)  # fmt: skip


def _settings(scope: str) -> Settings:
    return Settings(
        _env_file=None,
        role_scope=scope,
        sources={"adzuna_app_id": "id", "adzuna_app_key": "key", "reed_api_key": "reed"},
    )


def test_ai_ml_queries_are_the_ones_shipped_before_the_spec() -> None:
    """FR-22: the `ai_ml` scope sends exactly the earlier searches."""
    assert search_queries(RoleScope.AI_ML) == AI_ML_SEARCH_QUERIES
    assert SEARCH_QUERIES == AI_ML_SEARCH_QUERIES
    assert dwp_queries(RoleScope.AI_ML) == DWP_AI_ML_QUERIES == DEFAULT_QUERIES


def test_it_queries_cover_the_it_roles_and_keep_the_ai_ml_ones_first() -> None:
    """FR-22: the `it` scope adds the IT searches after the AI/ML ones (data scientist included)."""
    queries = search_queries(RoleScope.IT)
    assert queries == IT_SEARCH_QUERIES == (*AI_ML_SEARCH_QUERIES, *IT_ONLY_SEARCH_QUERIES)
    assert set(IT_PHRASES) <= set(IT_ONLY_SEARCH_QUERIES)
    assert "data scientist" in queries
    assert len(set(queries)) == len(queries)
    assert len({q.casefold() for q in queries}) == len(queries)


def test_dwp_it_queries_extend_the_ai_ml_ones() -> None:
    """FR-22: Work Hub searches widen with the scope."""
    queries = dwp_queries(RoleScope.IT)
    assert queries == DWP_IT_QUERIES
    assert queries[: len(DWP_AI_ML_QUERIES)] == DWP_AI_ML_QUERIES
    assert {"software developer", "IT support", "network engineer"} <= set(queries)
    assert len(set(queries)) == len(queries)


@pytest.mark.parametrize("scope", list(RoleScope))
def test_one_run_fits_the_declared_daily_quota_in_every_scope(scope: RoleScope) -> None:
    """FR-22: widening the searches must not spend more than half a source's daily quota."""
    for connector in (AdzunaConnector, ReedConnector):
        quota = connector.policy.rate_limit.daily_quota
        assert quota is not None
        assert len(search_queries(scope)) * connector.max_pages <= quota // 2


@pytest.mark.parametrize(
    ("scope", "expected"),
    [("ai_ml", AI_ML_SEARCH_QUERIES), ("it", IT_SEARCH_QUERIES)],
)
def test_keyed_connectors_take_their_queries_from_the_setting(
    scope: str, expected: tuple[str, ...]
) -> None:
    """FR-22: `role_scope` decides what Adzuna and Reed are asked."""
    settings = _settings(scope)
    assert AdzunaConnector.from_settings(settings).queries == expected
    assert ReedConnector.from_settings(settings).queries == expected


def test_a_connector_built_without_settings_keeps_the_ai_ml_queries() -> None:
    """FR-22: the constructor default is the earlier behaviour."""
    assert AdzunaConnector().queries == AI_ML_SEARCH_QUERIES
    assert ReedConnector().queries == AI_ML_SEARCH_QUERIES


@pytest.mark.parametrize(
    ("scope", "expected"), [("ai_ml", DWP_AI_ML_QUERIES), ("it", DWP_IT_QUERIES)]
)
def test_the_registry_builds_every_search_connector_for_the_scope(
    scope: str, expected: tuple[str, ...]
) -> None:
    """FR-22: the shipped registry passes the scope to Work Hub, Adzuna and Reed."""
    registry = build_registry(_settings(scope), environ={})
    dwp = registry.get_connector("dwp_work_hub")
    assert isinstance(dwp, DwpConnector)
    assert dwp.queries == expected
    for source_id in ("adzuna", "reed"):
        connector = registry.get_connector(source_id)
        assert isinstance(connector, SearchApiConnector)
        assert connector.queries == search_queries(RoleScope(scope))


async def _asked(connector: SearchApiConnector, param: str) -> list[str]:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params[param])
        return httpx.Response(200, json={"results": []})

    fake = FakeTime()
    shared = HttpClient(
        transport=httpx.MockTransport(handler),
        max_attempts=1,
        backoff_base_seconds=0,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    ctx = FetchContext(http=connector.build_client(shared), run_id="r1")
    assert [p async for p in connector.fetch(ctx)] == []
    return asked


@pytest.mark.parametrize(
    ("build", "param"),
    [(AdzunaConnector.from_settings, "what"), (ReedConnector.from_settings, "keywords")],
)
async def test_the_it_scope_sends_one_search_per_it_query(
    build: Callable[[Settings], SearchApiConnector], param: str
) -> None:
    """FR-22: with `role_scope=it` the IT phrases reach the source, in order."""
    asked = await _asked(build(_settings("it")), param)
    assert tuple(asked) == IT_SEARCH_QUERIES


def test_adzuna_secrets_stay_out_of_the_connector_repr() -> None:
    """The queries attribute adds nothing secret to the connector's state."""
    connector = AdzunaConnector(SecretStr("id-SECRET"), SecretStr("key-SECRET"))
    assert "SECRET" not in repr(connector.__dict__)
