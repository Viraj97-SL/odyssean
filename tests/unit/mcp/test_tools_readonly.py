"""SPEC-005 FR-47 (L81, AC-48): fixed read-only tools, excerpts only, suppression, no CV."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, insert, text
from sqlalchemy.pool import StaticPool

from odyssean.mcp import schemas, tools
from odyssean.snapshot.suppression import SUPPRESSED
from odyssean.storage.tables import metadata, snapshot, snapshot_metric, source_status
from snapshot_helpers import seed_jobs

MCP_SRC = Path(__file__).resolve().parents[3] / "src" / "odyssean" / "mcp"
LONG_DESCRIPTION = "Build models. " * 400 + "TAIL-MARKER-NEVER-RETURNED"
STAMP = datetime(2026, 12, 9, 10, tzinfo=UTC)


@pytest.fixture
def engine() -> Engine:
    eng = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    seed_jobs(
        eng,
        [
            {"job_id": "a1", "description": LONG_DESCRIPTION, "role_family": "ml_engineer"},
            {
                "job_id": "a2",
                "description": "Contact jane.doe@example.com or +44 7700 900123 about Python.",
                "role_family": "data_scientist",
                "seniority": "senior",
                "work_model": "remote",
                "city": "Leeds",
                "region": "Yorkshire",
            },
            {"job_id": "closed", "closed_at": STAMP, "description": "ml role"},
            {"job_id": "dup", "is_canonical": False, "description": "ml role"},
        ],
    )
    return eng


def _search(engine: Engine, **kwargs: Any) -> schemas.SearchJobsResult:
    with engine.connect() as conn:
        return tools.search_jobs(conn, schemas.SearchJobsArgs(**kwargs))


def test_schema_readonly_no_url_no_cv(engine: Engine) -> None:
    """FR-47/AC-48: valid results, URL refused, no CV or write surface, injection stays data."""
    result = _search(engine)
    assert {j.job_id for j in result.jobs} == {"a1", "a2"}  # closed and non-canonical hidden
    assert result.notice == schemas.UNTRUSTED_NOTICE
    with pytest.raises(ValidationError):
        schemas.SearchJobsArgs(query="http://evil.example/steal")
    hostile = ["'; DROP TABLE job; --", "%", "_", "a' OR '1'='1", "\\"]
    for query in hostile:
        _search(engine, query=query)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM job")).scalar_one() == 4


def test_excerpts_are_short_and_pii_stripped(engine: Engine) -> None:
    """FR-47: never the full text; emails and phone numbers are removed from the excerpt."""
    by_id = {j.job_id: j for j in _search(engine).jobs}
    assert len(by_id["a1"].excerpt) <= schemas.MAX_EXCERPT_CHARS
    assert "TAIL-MARKER-NEVER-RETURNED" not in json.dumps([j.model_dump() for j in by_id.values()])
    assert "@" not in by_id["a2"].excerpt
    assert "7700" not in by_id["a2"].excerpt


def test_search_filters(engine: Engine) -> None:
    """FR-47: role family, seniority, location, remote and text filters narrow the result."""
    assert [j.job_id for j in _search(engine, role_family="data_scientist").jobs] == ["a2"]
    assert [j.job_id for j in _search(engine, seniority="senior").jobs] == ["a2"]
    assert [j.job_id for j in _search(engine, remote=True).jobs] == ["a2"]
    assert [j.job_id for j in _search(engine, location="leeds").jobs] == ["a2"]
    assert [j.job_id for j in _search(engine, query="python").jobs] == ["a2"]
    assert _search(engine, query="no such words anywhere").count == 0
    assert len(_search(engine, limit=1).jobs) == 1


def _seed_metrics(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(snapshot).values(snapshot_id=1, week="2026-W50", built_at=STAMP, params={})
        )
        base: dict[str, Any] = {"snapshot_id": 1, "dimension2": None, "key2": None}
        rows: list[dict[str, Any]] = [
            {
                "metric": "open_roles",
                "dimension": None,
                "key": None,
                "value": None,
                "n": 480,
                "suppressed": False,
            },
            {
                "metric": "role_family",
                "dimension": "role_family",
                "key": "mlops",
                "value": None,
                "n": 41,
                "suppressed": False,
            },
            # A suppressed cell that wrongly still holds a value and a count.
            {
                "metric": "role_family",
                "dimension": "role_family",
                "key": "research",
                "value": 77777.0,
                "n": 3,
                "suppressed": True,
            },
            # Not flagged, but under the minimum cell size: still never exposed.
            {
                "metric": "role_family",
                "dimension": "role_family",
                "key": "analyst",
                "value": 55555.0,
                "n": 7,
                "suppressed": False,
            },
        ]
        conn.execute(insert(snapshot_metric), [{**base, **r} for r in rows])


def test_market_stats_never_exposes_suppressed_cells(engine: Engine) -> None:
    """FR-47, NFR-2: suppressed or under-minimum cells return "suppressed", no value, no count."""
    _seed_metrics(engine)
    with engine.connect() as conn:
        result = tools.market_stats(conn, schemas.MarketStatsArgs(metric="role_family"))
    cells = {c.key: c for c in result.cells}
    assert cells["mlops"].n == 41
    for key in ("research", "analyst"):
        assert cells[key].value == schemas.SUPPRESSED_VALUE
        assert cells[key].n is None
    dumped = result.model_dump_json()
    for leaked in ("77777", "55555", '"n":3', '"n":7'):
        assert leaked not in dumped
    assert result.week == "2026-W50"
    assert schemas.SUPPRESSED_VALUE == SUPPRESSED


def test_market_stats_unknown_week_is_empty(engine: Engine) -> None:
    """A week with no snapshot yields no cells rather than an error."""
    _seed_metrics(engine)
    with engine.connect() as conn:
        result = tools.market_stats(conn, schemas.MarketStatsArgs(week="2020-W01"))
    assert result.cells == []


def test_source_status_lists_states_without_error_text(engine: Engine) -> None:
    """FR-47: source states are reported; free-text error messages are not."""
    with engine.begin() as conn:
        conn.execute(
            insert(source_status).values(
                source_id="greenhouse",
                last_run_id="r1",
                status="degraded",
                last_attempt_at=STAMP,
                last_success_at=None,
                consecutive_failures=2,
                error_type="Timeout",
                error_message="secret-token=abc at https://internal.example",
            )
        )
        result = tools.source_status(conn)
    assert [(s.source_id, s.status, s.consecutive_failures) for s in result.sources] == [
        ("greenhouse", "degraded", 2)
    ]
    assert "secret-token" not in result.model_dump_json()


def _imported_modules(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_no_cv_store_and_no_network_access_in_the_package() -> None:
    """FR-47, T-64: the package imports no CV, profile, consent, network or write module."""
    forbidden = (
        "odyssean.cv",
        "odyssean.profile",
        "odyssean.privacy",
        "odyssean.match",
        "odyssean.apply",
        "odyssean.connectors",
        "odyssean.storage.cv_store",
        "odyssean.storage.cv_tables",
        "odyssean.storage.cv_counters",
        "odyssean.storage.migrate",
        "httpx",
        "requests",
        "urllib.request",
        "socket",
        "aiohttp",
    )
    for path in MCP_SRC.glob("*.py"):
        for module in _imported_modules(path):
            assert not module.startswith(forbidden), f"{path.name} imports {module}"


def test_tables_reachable_through_the_tools_are_the_job_and_snapshot_tables(
    engine: Engine,
) -> None:
    """FR-47: the tool queries touch only an allow-list of tables; no CV table exists there."""
    assert set(tools.READ_TABLES) == {
        "job",
        "job_enrichment",
        "snapshot",
        "snapshot_metric",
        "source_status",
    }
    assert not {t for t in metadata.tables if t.startswith("cv_")}
