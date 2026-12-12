"""C02: privacy, matching, cv and ui settings (FR-10, FR-11, NFR-9, SPEC-002 8.4)."""

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from odyssean.config.settings import Settings, env_var_names, redacted_config, render_config

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)


def _settings() -> Settings:
    return Settings(_env_file=None)


def test_defaults_are_local_and_private() -> None:
    """FR-10/FR-11: no cloud provider may see CV text, redaction is on, CV matching is off."""
    s = _settings()
    assert s.privacy.redaction_enabled is True
    assert s.privacy.cloud_gemini_allow_redacted_cv_text is False
    assert s.privacy.cloud_openai_allow_redacted_cv_text is False
    assert s.features.cv_matching is False
    assert s.features.cv_tailoring is False


def test_spec_defaults_for_matching_cv_and_ui() -> None:
    """SPEC-002 8.4 default values."""
    s = _settings()
    assert (s.matching.embedder, s.matching.retrieve_n, s.matching.rerank_m) == ("sbert", 200, 50)
    assert (s.matching.llm_judge_enabled, s.matching.llm_judge_k) == (False, 15)
    assert (s.cv.max_bytes, s.cv.max_pages) == (5 * 1024 * 1024, 10)
    assert s.cv.parse_timeout_s > 0
    assert s.ui.host == "127.0.0.1"


def test_redaction_cannot_be_disabled_by_env_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """NFR-9: env cannot switch redaction off; only the explicit per-run flag may."""
    monkeypatch.setenv("ODYSSEAN_PRIVACY_REDACTION_ENABLED", "false")
    with pytest.raises(ValidationError, match="--no-redaction"):
        _settings()


def test_redaction_env_true_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_PRIVACY_REDACTION_ENABLED", "true")
    assert _settings().privacy.redaction_enabled is True


def test_cloud_flag_is_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-10(a): the per-provider flag is configurable, and only per provider."""
    monkeypatch.setenv("ODYSSEAN_PRIVACY_CLOUD_GEMINI_ALLOW_REDACTED_CV_TEXT", "true")
    s = _settings()
    assert s.privacy.cloud_gemini_allow_redacted_cv_text is True
    assert s.privacy.cloud_openai_allow_redacted_cv_text is False


def test_rerank_window_cannot_exceed_retrieval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_MATCHING_RETRIEVE_N", "20")
    monkeypatch.setenv("ODYSSEAN_MATCHING_RERANK_M", "50")
    with pytest.raises(ValidationError, match="rerank_m"):
        _settings()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_hosts_accepted(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    monkeypatch.setenv("ODYSSEAN_UI_HOST", host)
    assert _settings().ui.host == host


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "example.com"])  # noqa: S104
def test_non_loopback_host_needs_explicit_flag(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    """FR-31/T-36: a non-loopback bind is refused unless allow_non_loopback is set."""
    monkeypatch.setenv("ODYSSEAN_UI_HOST", host)
    with pytest.raises(ValidationError, match="loopback"):
        _settings()
    monkeypatch.setenv("ODYSSEAN_UI_ALLOW_NON_LOOPBACK", "true")
    assert _settings().ui.host == host


@pytest.mark.parametrize("value", ["0", "-1"])
def test_cv_limits_must_be_positive(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("ODYSSEAN_CV_MAX_PAGES", value)
    with pytest.raises(ValidationError):
        _settings()


def test_config_show_includes_new_groups_without_secrets() -> None:
    shown = redacted_config(_settings())
    assert {"privacy", "matching", "cv", "ui"} <= set(shown)
    assert "privacy" in render_config(_settings())


def test_env_example_complete() -> None:
    """AC-46: every new setting is documented in .env.example."""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    documented = {
        line.lstrip("# ").split("=", 1)[0].strip()
        for line in text.splitlines()
        if line.lstrip("# ").startswith("ODYSSEAN_") and "=" in line
    }
    names = set(env_var_names(Settings))
    assert documented == names
    assert "ODYSSEAN_PRIVACY_REDACTION_ENABLED" in documented
    assert "ODYSSEAN_FEATURES_CV_MATCHING" in documented
