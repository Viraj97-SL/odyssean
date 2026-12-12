"""A02 (FR-1, FR-8, FR-19, FR-22, FR-26; AC-1): apply settings, allowlist floor, config caps."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from atalanta.apply.settings import (
    FLOOR_HOSTS,
    ApplySettings,
    load_apply_settings,
)
from atalanta.config.settings import Settings


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "atalanta.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_defaults_match_spec(tmp_path: Path) -> None:
    """FR-8, FR-19, FR-22: defaults when no config file exists."""
    s = load_apply_settings(tmp_path / "missing.toml")
    assert s.daily_cap == 5
    assert s.employer_cooldown_days == 7
    assert s.nav_min_interval_s == 1
    assert s.unmapped_threshold == 0.30
    assert s.llm.max_calls_per_form == 10
    assert s.audit.store_plain_values is False
    assert s.screenshots is False
    assert s.allowlist == FLOOR_HOSTS
    assert Settings(_env_file=None).features.assisted_apply is False  # FR-26


def test_floor_is_the_four_hosts() -> None:
    """FR-1: the hard-coded floor."""
    assert set(FLOOR_HOSTS) == {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "jobs.lever.co",
        "jobs.ashbyhq.com",
    }


@pytest.mark.parametrize(
    "host",
    [
        "linkedin.com",
        "www.linkedin.com",
        "uk.indeed.com",
        "indeed.com",
        "LinkedIn.com",
        "jobs.indeed.com.",
    ],
)
def test_linkedin_refused_at_load(tmp_path: Path, host: str) -> None:
    """FR-1: hard-blocked hosts and their subdomains are refused at load."""
    path = _write(tmp_path, f'[apply]\nallowlist = ["{host}"]\n')
    with pytest.raises(ValidationError, match="hard-blocked"):
        load_apply_settings(path)


@pytest.mark.parametrize(
    "host",
    [
        "https://jobs.example.com",
        "jobs.example.com/path",
        "*.example.com",
        "a b.com",
        "example.com:8080",
        "",
    ],
)
def test_malformed_allowlist_entries_refused(tmp_path: Path, host: str) -> None:
    """FR-1: only bare hostnames are accepted."""
    path = _write(tmp_path, f'[apply]\nallowlist = ["{host}"]\n')
    with pytest.raises(ValidationError):
        load_apply_settings(path)


def test_additions_extend_but_never_remove_floor(tmp_path: Path) -> None:
    path = _write(tmp_path, '[apply]\nallowlist = ["Jobs.Example.com"]\n')
    s = load_apply_settings(path)
    assert "jobs.example.com" in s.allowlist
    assert set(FLOOR_HOSTS) <= set(s.allowlist)


def test_caps_read_from_config_file(tmp_path: Path) -> None:
    path = _write(tmp_path, "[apply]\ndaily_cap = 2\nemployer_cooldown_days = 14\n")
    s = load_apply_settings(path)
    assert (s.daily_cap, s.employer_cooldown_days) == (2, 14)


def test_caps_not_overridable_by_env_or_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-8: environment variables never change caps; the loader has no override parameter."""
    for name in ("DAILY_CAP", "APPLY_DAILY_CAP", "EMPLOYER_COOLDOWN_DAYS", "APPLY_ALLOWLIST"):
        monkeypatch.setenv(f"ATALANTA_{name}", "99")
    monkeypatch.setenv("ATALANTA_APPLY_NAV_MIN_INTERVAL_S", "0")
    s = load_apply_settings(tmp_path / "missing.toml")
    assert (s.daily_cap, s.employer_cooldown_days, s.nav_min_interval_s) == (5, 7, 1)
    assert s.allowlist == FLOOR_HOSTS
    with pytest.raises(TypeError):
        load_apply_settings(tmp_path / "x.toml", daily_cap=50)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "line", ["nav_min_interval_s = 0.5", "daily_cap = -1", "unmapped_threshold = 1.5"]
)
def test_out_of_range_values_refused(tmp_path: Path, line: str) -> None:
    """FR-8: pacing below one second and nonsense caps are refused."""
    with pytest.raises(ValidationError):
        load_apply_settings(_write(tmp_path, f"[apply]\n{line}\n"))


def test_unknown_keys_refused(tmp_path: Path) -> None:
    """A typo in a safety setting must not be silently ignored."""
    with pytest.raises(ValidationError):
        load_apply_settings(_write(tmp_path, "[apply]\ndaily_capp = 9\n"))


def test_adapter_toggles_and_nested_tables(tmp_path: Path) -> None:
    body = "[apply.adapters.lever]\nenabled = false\n[apply.llm]\nmax_calls_per_form = 3\n"
    s = load_apply_settings(_write(tmp_path, body))
    assert s.adapters["lever"].enabled is False
    assert s.adapters["greenhouse"].enabled is True
    assert s.llm.max_calls_per_form == 3


def test_settings_are_frozen() -> None:
    s = ApplySettings()
    with pytest.raises(ValidationError):
        s.daily_cap = 50  # type: ignore[misc]
