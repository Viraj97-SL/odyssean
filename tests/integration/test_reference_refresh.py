"""FR-9, FR-12 (T56): the runner refreshes the sponsor register and ONS series when enabled."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import Engine, func, select

from atalanta.connectors.http.client import HttpClient
from atalanta.connectors.registry import SourceRegistry
from atalanta.connectors.sponsor_register import PAGE_URL, SponsorRegisterConnector
from atalanta.pipeline.runner import RunConfig, RunResult, run_pipeline
from atalanta.pipeline.stage import SourceStatus
from atalanta.reference.ons import ONS_CACHE_NAME, OnsVacanciesConnector
from atalanta.storage.tables import metadata, sponsor
from conftest import FakeTime

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
CSV_PATH = (
    "/media/6b1bbe9432c9f5eec411ede7/SP_-_Worker_and_Temporary_Worker_Web_Register_-_2026-12-11.csv"
)


class Web:
    """gov.uk and ONS in memory; `ons_status` lets a test break the ONS side."""

    def __init__(self, ons_status: int = 200) -> None:
        self.ons_status = ons_status
        self.hosts: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        self.hosts.append(host)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if str(request.url) == PAGE_URL:
            return httpx.Response(
                200, text=(FIXTURES / "sponsor_register/publication_page.html").read_text("utf-8")
            )
        if request.url.path == CSV_PATH:
            return httpx.Response(
                200, content=(FIXTURES / "sponsor_register/register_sample.csv").read_bytes()
            )
        if host == "www.ons.gov.uk":
            return httpx.Response(
                self.ons_status, content=(FIXTURES / "ons/ap2y_lms.json").read_bytes()
            )
        return httpx.Response(404)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


async def _run(
    engine: Engine, web: Web, tmp_path: Path, fake: FakeTime, *, disabled: tuple[str, ...] = ()
) -> RunResult:
    registry = SourceRegistry(environ={}, disabled=disabled)
    registry.register(SponsorRegisterConnector())
    registry.register(OnsVacanciesConnector())
    http = HttpClient(
        transport=httpx.MockTransport(web.handler),
        max_attempts=1,
        backoff_base_seconds=0,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    config = RunConfig(
        description_max_chars=15_000,
        raw_retention_days=90,
        now=lambda: NOW,
        reference_dir=tmp_path / "reference",
    )
    async with http:
        return await run_pipeline(engine, registry, http, run_id="r1", config=config, stages=[])


def _sponsor_rows(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(sponsor)).scalar_one()


async def test_enabled_reference_sources_are_refreshed(
    engine: Engine, tmp_path: Path, fake_time: FakeTime
) -> None:
    result = await _run(engine, Web(), tmp_path, fake_time)
    assert {s.source_id: s.status for s in result.sources} == {
        "ons_vacancies": SourceStatus.OK,
        "sponsor_register": SourceStatus.OK,
    }
    assert _sponsor_rows(engine) > 0
    assert (tmp_path / "reference" / ONS_CACHE_NAME).exists()


async def test_disabled_reference_sources_make_no_request(
    engine: Engine, tmp_path: Path, fake_time: FakeTime
) -> None:
    web = Web()
    await _run(engine, web, tmp_path, fake_time, disabled=("ons_vacancies", "sponsor_register"))
    assert web.hosts == []
    assert _sponsor_rows(engine) == 0


async def test_a_failing_reference_source_does_not_stop_the_run(
    engine: Engine, tmp_path: Path, fake_time: FakeTime
) -> None:
    result = await _run(engine, Web(ons_status=500), tmp_path, fake_time)
    by_id = {s.source_id: s for s in result.sources}
    assert by_id["ons_vacancies"].status is SourceStatus.FAILED
    assert by_id["sponsor_register"].status is SourceStatus.OK
    assert _sponsor_rows(engine) > 0
    assert result.status.value == "degraded"
