"""FR-47 (AC-47), FR-13 (AC-13), G1: a whole run on SQLite with no keys and zero LLM calls.

The web is the committed synthetic fixtures; nothing touches the network.
"""

import importlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from typer.testing import CliRunner

from conftest import FakeTime
from odyssean.cli import app, wiring
from odyssean.config.settings import Settings
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job, job_enrichment, source_status
from web_fixtures import RecordedWeb

runner = CliRunner()
SETUP = [
    ["db", "init"],
    ["employers", "add", "Larkspur AI", "--vendor", "greenhouse", "--slug", "larkspur"],
]


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime, tmp_path: Path) -> RecordedWeb:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)  # no keys of any kind
    monkeypatch.chdir(tmp_path)  # no .env either
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    recorded = RecordedWeb()
    monkeypatch.setattr(wiring, "make_http_client", lambda _s: recorded.client(fake_time))
    for command in SETUP:
        assert runner.invoke(app, command).exit_code == 0
    return recorded


def _report() -> dict[str, Any]:
    result = runner.invoke(app, ["report", "last", "--json"])
    assert result.exit_code == 0, result.output
    report: dict[str, Any] = json.loads(result.output)
    return report


def _query(tmp_path: Path, statement: Any) -> list[Any]:
    engine = create_db_engine(Settings(_env_file=None, data_dir=tmp_path / "data"))
    try:
        with engine.connect() as conn:
            return list(conn.execute(statement).all())
    finally:
        engine.dispose()


def test_llm_calls_zero(web: RecordedWeb, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-47, G1: a clean run succeeds with no key, makes zero LLM calls, loads no LLM adapter."""
    real_import = importlib.import_module

    def guarded(name: str, package: str | None = None) -> Any:
        assert not name.startswith("odyssean.llm.adapters"), f"adapter loaded: {name}"
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", guarded)
    result = runner.invoke(app, ["run"])
    assert result.exit_code == 0, result.output
    report = _report()
    assert report["status"] in {"ok", "degraded"}
    assert report["llm"]["llm_calls"] == 0
    assert report["llm"]["cost_usd"] == 0
    stages = {stage["name"]: stage for stage in report["stages"]}
    assert set(stages) == {"normalise", "dedup", "lifecycle", "enrich"}
    assert all(stage["status"] == "ok" for stage in stages.values())
    assert _query(tmp_path, select(func.count()).select_from(job))[0][0] > 0
    assert _query(tmp_path, select(func.count()).select_from(job_enrichment))[0][0] > 0


def test_every_default_source_ran_and_none_failed(web: RecordedWeb, tmp_path: Path) -> None:
    """FR-5: default-on sources fetch (or refresh); the opt-in ones do not run at all."""
    assert runner.invoke(app, ["run"]).exit_code == 0
    by_id = {s["source_id"]: s for s in _report()["sources"]}
    assert by_id["greenhouse"]["postings"] > 0
    assert by_id["hn_whos_hiring"]["postings"] > 0
    assert by_id["sponsor_register"]["status"] == "ok"
    assert by_id["ons_vacancies"]["status"] == "ok"
    assert {"adzuna", "reed", "dwp_work_hub"}.isdisjoint(by_id)
    assert not any("adzuna" in url or "reed.co.uk" in url for url in web.requests)
    rows = _query(tmp_path, select(source_status.c.source_id))
    assert "greenhouse" in {r[0] for r in rows}


def test_enabled_keyed_source_without_a_key_is_skipped_without_a_request(
    web: RecordedWeb,
) -> None:
    """AC-13: no Adzuna key means `skipped (not configured)` and no request is sent."""
    assert runner.invoke(app, ["sources", "enable", "adzuna"]).exit_code == 0
    assert runner.invoke(app, ["run"]).exit_code == 0
    adzuna = next(s for s in _report()["sources"] if s["source_id"] == "adzuna")
    assert adzuna["status"] == "skipped"
    assert "ODYSSEAN_SOURCES_ADZUNA_APP_ID" in adzuna["reason"]
    assert not any("adzuna" in url for url in web.requests)


def test_a_second_run_adds_no_duplicate_jobs(web: RecordedWeb, tmp_path: Path) -> None:
    """AC-17 end to end: the same postings on the next run update, not duplicate."""
    assert runner.invoke(app, ["run"]).exit_code == 0
    first = _query(tmp_path, select(func.count()).select_from(job))[0][0]
    assert runner.invoke(app, ["run"]).exit_code == 0
    assert _query(tmp_path, select(func.count()).select_from(job))[0][0] == first
