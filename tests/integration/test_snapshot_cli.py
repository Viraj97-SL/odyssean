"""FR-32, FR-38, FR-40, FR-41, FR-42 (T68): `snapshot build|send` and `run --weekly` end to end."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import respx
from sqlalchemy import select
from typer.testing import CliRunner

from conftest import FakeTime
from odyssean.cli import app, wiring
from odyssean.config.settings import Settings
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import run, snapshot, snapshot_metric
from snapshot_helpers import TODAY, WEEK, seed_jobs
from web_fixtures import RecordedWeb

runner = CliRunner()
SNAPSHOTS = "snapshots"


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data"
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(data))
    monkeypatch.setenv("ODYSSEAN_SNAPSHOT_USE", "noncommercial")
    monkeypatch.setattr(wiring, "today", lambda: TODAY)
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    return data


def _engine(data: Path) -> Any:
    return create_db_engine(Settings(_env_file=None, data_dir=data))


def _jobs(count: int, source: str, **extra: Any) -> list[dict[str, Any]]:
    return [{"source": source, "salary_min": 60_000, "salary_max": 70_000, **extra}] * count


def _seed(data: Path, jobs: list[dict[str, Any]]) -> None:
    engine = _engine(data)
    try:
        seed_jobs(engine, [{**j, "job_id": f"j{i}"} for i, j in enumerate(jobs)])
    finally:
        engine.dispose()


def _healthy(data: Path) -> None:
    _seed(data, _jobs(150, "greenhouse") + _jobs(100, "adzuna", role_family="data_scientist"))


def test_forced_source_exits_3_and_writes_nothing(home: Path) -> None:
    """AC-40: naming a never-publish source with --sources exits 3 and writes nothing."""
    _healthy(home)
    result = runner.invoke(app, ["snapshot", "build", "--week", WEEK, "--sources", "linkedin"])
    assert result.exit_code == 3
    assert "linkedin" in result.output
    assert not (home / SNAPSHOTS).exists()


def test_build_writes_email_charts_linkedin_and_manifest(home: Path) -> None:
    """AC-41: HTML and text email, PNGs, LinkedIn text and the manifest."""
    _healthy(home)
    result = runner.invoke(app, ["snapshot", "build", "--week", WEEK])
    assert result.exit_code == 0, result.output
    out = home / SNAPSHOTS / WEEK
    for name in ("email.html", "email.txt", "linkedin.txt", "subject.txt", "manifest.json"):
        assert (out / name).is_file()
    assert len(list((out / "charts").glob("*_portrait.png"))) >= 5
    assert len(list((out / "charts").glob("*_landscape.png"))) >= 5
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["use"] == "noncommercial"
    assert len((out / "linkedin.txt").read_text(encoding="utf-8")) <= 3000
    assert "Westwatch" in (out / "email.txt").read_text(encoding="utf-8")


def test_build_stores_the_aggregates_for_later_analysis(home: Path) -> None:
    """SPEC-004 AC-10: a successful build also writes `snapshot` and `snapshot_metric` rows."""
    _healthy(home)
    assert runner.invoke(app, ["snapshot", "build", "--week", WEEK]).exit_code == 0
    engine = _engine(home)
    try:
        with engine.connect() as conn:
            weeks = conn.execute(select(snapshot.c.week)).scalars().all()
            metrics = set(conn.execute(select(snapshot_metric.c.metric)).scalars())
    finally:
        engine.dispose()
    assert weeks == [WEEK]
    assert {"open_roles", "breakdown_cell", "salary_median"} <= metrics


def test_refused_build_stores_nothing(home: Path) -> None:
    _healthy(home)
    assert (
        runner.invoke(app, ["snapshot", "build", "--week", WEEK, "--sources", "linkedin"]).exit_code
        == 3
    )
    engine = _engine(home)
    try:
        with engine.connect() as conn:
            assert conn.execute(select(snapshot.c.week)).first() is None
    finally:
        engine.dispose()


def test_unset_use_excludes_noncommercial_sources(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-40: with `use` unset, Adzuna rows are left out of the snapshot."""
    monkeypatch.delenv("ODYSSEAN_SNAPSHOT_USE")
    _seed(home, _jobs(250, "greenhouse") + _jobs(100, "adzuna"))
    assert runner.invoke(app, ["snapshot", "build", "--week", WEEK]).exit_code == 0
    manifest = json.loads((home / SNAPSHOTS / WEEK / "manifest.json").read_text(encoding="utf-8"))
    adzuna = next(s for s in manifest["sources"] if s["source_id"] == "adzuna")
    assert adzuna["included"] is False


def test_small_week_publishes_the_sections_that_clear(home: Path) -> None:
    """ADR-0008: no fixed total floor (this week of 120 used to be refused under 200); the
    cell rule still hides what is under 20, and the email names the sections left out."""
    _seed(home, _jobs(120, "greenhouse"))
    result = runner.invoke(app, ["snapshot", "build", "--week", WEEK])
    assert result.exit_code == 0, result.output
    text = (home / SNAPSHOTS / WEEK / "email.txt").read_text(encoding="utf-8")
    assert "120 open UK AI and ML roles" in text
    assert "Not shown this week" in text


def test_nothing_clearing_the_cell_rule_refuses_and_writes_nothing(home: Path) -> None:
    """ADR-0008: refused (exit 3) only when no section clears the cell rule."""
    _seed(home, _jobs(12, "greenhouse"))
    result = runner.invoke(app, ["snapshot", "build", "--week", WEEK])
    assert result.exit_code == 3
    assert "no section" in result.output
    assert not (home / SNAPSHOTS).exists()


def test_min_total_is_ignored_with_a_warning(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """ADR-0008: the retired floor setting neither blocks a build nor goes unnoticed."""
    monkeypatch.setenv("ODYSSEAN_SNAPSHOT_MIN_TOTAL", "5000")
    _seed(home, _jobs(120, "greenhouse"))
    with caplog.at_level("WARNING", logger="odyssean.config"):
        result = runner.invoke(app, ["snapshot", "build", "--week", WEEK])
    assert result.exit_code == 0, result.output
    assert "ODYSSEAN_SNAPSHOT_MIN_TOTAL is deprecated" in caplog.text


def test_validation_failure_exits_3_and_leaves_no_files(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-42: a failing check stops the build with exit 3 and no output directory."""
    _healthy(home)
    monkeypatch.setenv("ODYSSEAN_SNAPSHOT_LINKEDIN_CHAR_LIMIT", "500")
    result = runner.invoke(app, ["snapshot", "build", "--week", WEEK])
    assert result.exit_code == 3
    assert not (home / SNAPSHOTS).exists()


def test_salary_divergence_fails_the_build(home: Path) -> None:
    """AC-42: this week's median far from the rolling median stops publication."""
    this_week = _jobs(150, "greenhouse", salary_min=100_000, salary_max=100_000)
    earlier = _jobs(400, "greenhouse", salary_min=50_000, salary_max=50_000, weeks_back=2)
    _seed(home, this_week + earlier + _jobs(100, "adzuna", salary_min=100_000, salary_max=100_000))
    result = runner.invoke(app, ["snapshot", "build", "--week", WEEK])
    assert result.exit_code == 3
    assert "salary_divergence" in result.output
    assert not (home / SNAPSHOTS).exists()


def test_out_outside_data_dir_is_dry_run_without_confirm(home: Path, tmp_path: Path) -> None:
    """FR-32: writing outside the data directory is dry-run unless --confirm."""
    _healthy(home)
    target = tmp_path / "elsewhere"
    result = runner.invoke(app, ["snapshot", "build", "--week", WEEK, "--out", str(target)])
    assert result.exit_code == 0
    assert "dry-run" in result.output
    assert not target.exists()
    confirmed = ["snapshot", "build", "--week", WEEK, "--out", str(target), "--confirm"]
    assert runner.invoke(app, confirmed).exit_code == 0
    assert (target / "email.html").is_file()


def test_bad_week_is_a_usage_error(home: Path) -> None:
    assert runner.invoke(app, ["snapshot", "build", "--week", "2026-50"]).exit_code == 2


def test_send_is_dry_run_unless_confirmed_and_records_the_result(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-41: dry-run prints a masked recipient and sends nothing; --confirm sends and the
    SendResult lands in the run report."""
    _healthy(home)
    assert runner.invoke(app, ["snapshot", "build", "--week", WEEK]).exit_code == 0
    monkeypatch.setenv("ODYSSEAN_EMAIL_RECIPIENTS", "reader@example.org")
    monkeypatch.setenv("ODYSSEAN_EMAIL_TRANSPORT", "resend")
    monkeypatch.setenv("ODYSSEAN_EMAIL_SENDER", "weekly@example.org")
    monkeypatch.setenv("ODYSSEAN_EMAIL_RESEND_API_KEY", "re_test_key")
    engine = _engine(home)
    with engine.begin() as conn:
        conn.execute(
            run.insert().values(
                run_id="r1",
                started_at=__import__("datetime").datetime(
                    2026, 12, 12, tzinfo=__import__("datetime").UTC
                ),
                status="ok",
                report={"run_id": "r1"},
            )
        )
    dry = runner.invoke(app, ["snapshot", "send"])
    assert dry.exit_code == 0
    assert "r***@e***.org" in dry.output
    assert "reader@example.org" not in dry.output
    with respx.mock() as mock:
        route = mock.post("https://api.resend.com/emails").respond(200, json={"id": "m1"})
        live = runner.invoke(app, ["snapshot", "send", "--confirm"])
    assert live.exit_code == 0, live.output
    assert route.called
    with engine.connect() as conn:
        report = conn.execute(select(run.c.report).where(run.c.run_id == "r1")).scalar_one()
    engine.dispose()
    assert report["snapshot_send"]["status"] == "sent"
    assert report["snapshot_send"]["recipients_masked"] == ["r***@e***.org"]
    assert "reader@example.org" not in json.dumps(report)


def test_run_weekly_on_a_fresh_database_reports_nothing_yet_and_exits_zero(
    home: Path, monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime
) -> None:
    """First run on a new DB: the last complete week is empty and no snapshot exists yet.

    That is not a crash (exit 3 showed as "Crashed" on Railway): say so, exit 0, send nothing.
    """
    monkeypatch.setattr(wiring, "make_http_client", lambda _s: RecordedWeb().client(fake_time))
    monkeypatch.setattr(wiring, "today", lambda: date(2026, 12, 12))
    employer = ["employers", "add", "Larkspur AI", "--vendor", "greenhouse", "--slug", "larkspur"]
    assert runner.invoke(app, employer).exit_code == 0
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post("https://api.resend.com/emails").respond(200, json={"id": "m1"})
        result = runner.invoke(app, ["run", "--weekly", "--confirm"])
    assert result.exit_code == 0, result.output
    assert "nothing to report yet" in result.output
    assert "2026-W49" in result.output
    assert not route.called
    assert not (home / SNAPSHOTS).exists()


def test_run_weekly_still_fails_on_an_empty_week_once_a_snapshot_exists(
    home: Path, monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime
) -> None:
    """An empty week on an established database is an anomaly, not a first run: keep exit 3."""
    monkeypatch.setattr(wiring, "make_http_client", lambda _s: RecordedWeb().client(fake_time))
    monkeypatch.setattr(wiring, "today", lambda: date(2026, 12, 12))
    engine = _engine(home)
    with engine.begin() as conn:
        conn.execute(
            snapshot.insert().values(
                week="2026-W48",
                built_at=datetime(2026, 12, 5, tzinfo=UTC),
                params={},
            )
        )
    engine.dispose()
    employer = ["employers", "add", "Larkspur AI", "--vendor", "greenhouse", "--slug", "larkspur"]
    assert runner.invoke(app, employer).exit_code == 0
    result = runner.invoke(app, ["run", "--weekly"])
    assert result.exit_code == 3
    assert "no section" in result.output
