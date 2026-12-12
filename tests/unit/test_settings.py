"""FR-46 (AC-46), FR-36, FR-40, FR-47, NFR-5: settings come from env, secrets are redacted."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from atalanta.config.settings import (
    REDACTED,
    Settings,
    env_var_names,
    redacted_config,
    render_config,
)

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"
SECRET = "s3cret-value-123"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for key in [k for k in os.environ if k.startswith("ATALANTA_")]:
        monkeypatch.delenv(key)


def _settings() -> Settings:
    return Settings(_env_file=None)


def test_defaults_are_safe() -> None:
    """Default config: no LLM provider, tailoring off, snapshot gate unset (fails closed)."""
    s = _settings()
    assert s.llm.provider == "none"
    assert s.features.cv_tailoring is False
    assert s.snapshot.use is None
    assert s.snapshot.min_cell == 20
    assert s.llm.max_cost_usd_per_run == 1.0
    assert s.raw_retention_days == 90


def test_env_prefix_and_nested_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nested keys use one underscore: ATALANTA_SNAPSHOT_USE, ATALANTA_LLM_MAX_CALLS_PER_RUN."""
    monkeypatch.setenv("ATALANTA_SNAPSHOT_USE", "noncommercial")
    monkeypatch.setenv("ATALANTA_LLM_MAX_CALLS_PER_RUN", "5")
    monkeypatch.setenv("ATALANTA_DATA_DIR", "somewhere")
    monkeypatch.setenv("ATALANTA_FEATURES_CV_TAILORING", "true")
    s = _settings()
    assert s.snapshot.use == "noncommercial"
    assert s.llm.max_calls_per_run == 5
    assert s.data_dir == Path("somewhere")
    assert s.features.cv_tailoring is True


def test_invalid_snapshot_use_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATALANTA_SNAPSHOT_USE", "whatever")
    with pytest.raises(ValidationError):
        _settings()


def test_min_cell_cannot_go_below_20_in_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-38: lowering below 20 needs the CLI override, never plain config."""
    monkeypatch.setenv("ATALANTA_SNAPSHOT_MIN_CELL", "5")
    with pytest.raises(ValidationError):
        _settings()


def test_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-46: a secret value appears as *** in the effective config, never in clear."""
    monkeypatch.setenv("ATALANTA_LLM_API_KEY", SECRET)
    monkeypatch.setenv("ATALANTA_DATABASE_URL", f"postgresql://u:{SECRET}@h/db")
    s = _settings()
    dumped = redacted_config(s)
    assert dumped["llm"]["api_key"] == REDACTED
    assert dumped["database_url"] == REDACTED
    assert SECRET not in render_config(s)
    assert SECRET not in repr(s)
    assert json.loads(render_config(s))["llm"]["api_key"] == REDACTED


def test_unset_secret_is_not_shown_as_set() -> None:
    assert redacted_config(_settings())["llm"]["api_key"] is None


def test_env_example_complete() -> None:
    """AC-46: every setting read by code is documented in .env.example, and vice versa."""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    documented = {
        line.lstrip("# ").split("=", 1)[0].strip()
        for line in text.splitlines()
        if line.lstrip("# ").startswith("ATALANTA_") and "=" in line
    }
    assert documented == set(env_var_names(Settings))


def test_env_example_has_no_real_secrets() -> None:
    for raw in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = raw.lstrip("# ")
        if line.startswith("ATALANTA_") and ("KEY" in line or "PASSWORD" in line or "URL" in line):
            value = line.split("=", 1)[-1].strip()
            assert value == "" or "example" in value or "changeme" in value


def test_load_settings_reads_process_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from atalanta.config.settings import load_settings

    monkeypatch.setenv("ATALANTA_LOG_LEVEL", "DEBUG")
    assert load_settings().log_level == "DEBUG"
