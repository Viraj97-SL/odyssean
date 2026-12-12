"""FR-5 (AC-5), FR-13: `sources list | enable | disable | check` and the saved choices."""

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from atalanta.cli import EXIT_POLICY_REFUSAL, app, wiring
from atalanta.cli.source_state import SourceChoices, load_choices, save_choices
from atalanta.config.settings import Settings
from atalanta.domain.errors import ConfigurationError
from conftest import FakeTime
from web_fixtures import RecordedWeb

runner = CliRunner()


@pytest.fixture(autouse=True)
def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for key in [k for k in os.environ if k.startswith("ATALANTA_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)  # no stray .env
    monkeypatch.setenv("ATALANTA_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


def _row(output: str, source_id: str) -> list[str]:
    lines = [line.split() for line in output.splitlines() if line.startswith(f"{source_id} ")]
    assert lines, f"no row for {source_id} in:\n{output}"
    return lines[0]


def test_sources_list_tiers() -> None:
    """AC-5: default_on shows enabled, opt_in disabled, avoid blocked; connectors are registered."""
    result = runner.invoke(app, ["sources", "list"])
    assert result.exit_code == 0
    for shipped in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "personio"):
        assert _row(result.output, shipped)[2] == "enabled"
    for default_on in ("hn_whos_hiring", "sponsor_register", "ons_vacancies"):
        assert _row(result.output, default_on)[2] == "enabled"
    assert _row(result.output, "adzuna")[2] == "disabled"
    assert _row(result.output, "dwp_work_hub")[2] == "disabled"
    assert _row(result.output, "linkedin")[2] == "blocked"
    assert "linkedin is blocked:" in result.output


def test_enable_avoid_tier_is_refused_with_the_reason() -> None:
    """AC-5: `sources enable linkedin` exits non-zero (3) and states why."""
    result = runner.invoke(app, ["sources", "enable", "linkedin"])
    assert result.exit_code == EXIT_POLICY_REFUSAL
    assert "avoid" in result.output
    assert "bans crawlers" in result.output


def test_enable_unknown_source_is_a_usage_error() -> None:
    result = runner.invoke(app, ["sources", "enable", "no_such_source"])
    assert result.exit_code == 2
    assert "unknown source" in result.output


def test_enable_opt_in_persists_and_reports_missing_credentials() -> None:
    """AC-13: enabling Adzuna without keys is accepted but the source waits for its keys."""
    enabled = runner.invoke(app, ["sources", "enable", "adzuna"])
    assert enabled.exit_code == 0
    assert "ATALANTA_SOURCES_ADZUNA_APP_ID" in enabled.output
    listed = runner.invoke(app, ["sources", "list"])
    assert _row(listed.output, "adzuna")[2] == "needs_credentials"


def test_credentials_in_dotenv_count(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A key that exists only in `.env` is seen by the registry, not just `os.environ`."""
    (tmp_path / ".env").write_text("ATALANTA_SOURCES_REED_API_KEY=k-from-dotenv\n", "utf-8")
    runner.invoke(app, ["sources", "enable", "reed"])
    listed = runner.invoke(app, ["sources", "list"])
    assert _row(listed.output, "reed")[2] == "enabled"
    assert "k-from-dotenv" not in listed.output


def test_disable_default_on_source_persists() -> None:
    assert runner.invoke(app, ["sources", "disable", "greenhouse"]).exit_code == 0
    listed = runner.invoke(app, ["sources", "list"])
    assert _row(listed.output, "greenhouse")[2] == "disabled"
    assert runner.invoke(app, ["sources", "enable", "greenhouse"]).exit_code == 0
    assert _row(runner.invoke(app, ["sources", "list"]).output, "greenhouse")[2] == "enabled"


def test_choices_round_trip_and_corrupt_file_is_an_error(tmp_path: Path) -> None:
    save_choices(tmp_path, SourceChoices().with_enabled("adzuna").with_disabled("lever"))
    loaded = load_choices(tmp_path)
    assert loaded.enabled == {"adzuna"}
    assert loaded.disabled == {"lever"}
    (tmp_path / "sources.json").write_text("{not json", "utf-8")
    with pytest.raises(ConfigurationError):
        load_choices(tmp_path)


def test_credential_environ_merges_dotenv_values() -> None:
    settings = Settings(_env_file=None, sources={"reed_api_key": "abc"})
    assert wiring.credential_environ(settings)["ATALANTA_SOURCES_REED_API_KEY"] == "abc"


def test_http_client_caches_under_the_data_dir(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path / "d")
    wiring.make_http_client(settings)
    assert (tmp_path / "d" / wiring.HTTP_CACHE_DIRNAME).is_dir()


def test_check_samples_enabled_sources_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime, tmp_path: Path
) -> None:
    web = RecordedWeb()
    monkeypatch.setattr(wiring, "make_http_client", lambda _s: web.client(fake_time))
    result = runner.invoke(app, ["sources", "check", "hn_whos_hiring"])
    assert result.exit_code == 0
    assert "hn_whos_hiring" in result.output
    assert "ok" in result.output
    assert not (tmp_path / "data" / "atalanta.db").exists()


def test_check_blocked_source_is_a_policy_refusal() -> None:
    result = runner.invoke(app, ["sources", "check", "linkedin"])
    assert result.exit_code == EXIT_POLICY_REFUSAL
    assert "blocked" in result.output


def test_check_reference_sources_are_not_sampled(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime
) -> None:
    web = RecordedWeb()
    monkeypatch.setattr(wiring, "make_http_client", lambda _s: web.client(fake_time))
    result = runner.invoke(app, ["sources", "check", "sponsor_register"])
    assert result.exit_code == 0
    assert "not sampled" in result.output
    assert web.requests == []


def test_choices_file_is_json(tmp_path: Path) -> None:
    save_choices(tmp_path, SourceChoices().with_enabled("reed"))
    assert json.loads((tmp_path / "sources.json").read_text("utf-8")) == {
        "enabled": ["reed"],
        "disabled": [],
    }
