"""T-50, NFR-6 (A65): `apply doctor` reports pinned versions and warns on a stale browser."""

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from atalanta.apply.doctor import (
    PIN_CADENCE_DAYS,
    BrowserFacts,
    collect_facts,
    evaluate,
    pinned_chromium,
    render,
)
from atalanta.cli.app import app

NOW = datetime(2026, 12, 12, tzinfo=UTC)


def _facts(
    *,
    age_days: int | None = 10,
    installed: tuple[str, ...] = ("1259",),
    playwright: str | None = "1.66.0",
) -> BrowserFacts:
    return BrowserFacts(
        playwright_version=playwright,
        pinned_revision="1259",
        pinned_browser_version="160.0.8195.19",
        installed_revisions=installed,
        installed_at=None if age_days is None else NOW - timedelta(days=age_days),
    )


def _codes(facts: BrowserFacts) -> dict[str, str]:
    return {f.code: f.level for f in evaluate(facts, NOW).findings}


def test_warns_on_stale_browser() -> None:
    """T-50: a browser build installed longer ago than the pin cadence raises a warning."""
    codes = _codes(_facts(age_days=PIN_CADENCE_DAYS + 1))
    assert codes["browser_stale"] == "warn"
    assert "browser_missing" not in codes


def test_fresh_browser_is_ok() -> None:
    """T-50: within the cadence there are no warnings or errors."""
    report = evaluate(_facts(age_days=PIN_CADENCE_DAYS - 1), NOW)
    assert [f.level for f in report.findings] == ["ok"]
    assert not report.has_errors


def test_missing_pinned_browser_is_an_error_with_a_manual_hint() -> None:
    """NFR-6: a missing build is an error that tells the user the command; nothing is run."""
    report = evaluate(_facts(age_days=None, installed=()), NOW)
    assert report.has_errors
    text = render(report)
    assert "playwright install chromium" in text


def test_other_revision_installed_is_reported_as_mismatch() -> None:
    """T-50: only an older revision is present, so the pinned build is missing."""
    codes = _codes(_facts(age_days=5, installed=("1254",)))
    assert codes["browser_missing"] == "error"


def test_missing_playwright_is_an_error() -> None:
    """NFR-6: without the `apply` extra the doctor says so."""
    report = evaluate(_facts(playwright=None), NOW)
    assert {f.code for f in report.findings} >= {"playwright_missing"}
    assert report.has_errors


def test_playwright_outside_the_pin_is_a_warning() -> None:
    """T-50: a Playwright version outside the pinned range is flagged."""
    assert _codes(_facts(playwright="2.0.0"))["playwright_unpinned"] == "warn"
    assert "playwright_unpinned" not in _codes(_facts(playwright="1.70.1"))


def test_collect_facts_reads_install_date_of_the_pinned_revision(tmp_path: Path) -> None:
    """T-50: the age comes from the install marker of the pinned revision's folder."""
    build = tmp_path / "chromium-1259"
    build.mkdir()
    marker = build / "INSTALLATION_COMPLETE"
    marker.write_text("", encoding="utf-8")
    long_ago = (NOW - timedelta(days=200)).timestamp()
    os.utime(marker, (long_ago, long_ago))
    (tmp_path / "chromium-1254").mkdir()
    facts = collect_facts(tmp_path)
    assert facts.installed_revisions == ("1254", "1259")
    assert facts.installed_at is not None
    assert evaluate(facts, NOW).findings[-1].code == "browser_stale"


def test_pinned_chromium_comes_from_the_playwright_package() -> None:
    """NFR-6: the pinned revision and browser version are read from the installed package."""
    revision, version = pinned_chromium()
    assert revision is not None
    assert revision.isdigit()
    assert version is not None


def test_doctor_never_installs_or_updates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """T-50: collecting facts and evaluating never starts a subprocess or touches the network."""

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("doctor must not run subprocesses")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    render(evaluate(collect_facts(tmp_path), NOW))
    assert list(tmp_path.iterdir()) == []


def test_cli_apply_doctor_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """NFR-6: `atalanta apply doctor` prints the versions and exits 1 when the build is missing."""
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    result = CliRunner().invoke(app, ["apply", "doctor"])
    assert result.exit_code == 1
    assert "playwright" in result.output.casefold()
    revision, _ = pinned_chromium()
    build = tmp_path / f"chromium-{revision}"
    build.mkdir()
    (build / "INSTALLATION_COMPLETE").write_text("", encoding="utf-8")
    ok = CliRunner().invoke(app, ["apply", "doctor"])
    assert ok.exit_code == 0, ok.output
    assert json.loads(CliRunner().invoke(app, ["apply", "doctor", "--json"]).output)["findings"]
