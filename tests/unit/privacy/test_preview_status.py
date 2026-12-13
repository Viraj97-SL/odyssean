"""FR-12, AC-12, C38: `privacy preview` shows the exact redacted payload with no network call;
`privacy status` lists providers, consent dates and redaction model versions."""

import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cvgen.generate import write_persona
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import PrivacySettings, Settings
from odyssean.metrics.personas import PERSONAS, canaries
from odyssean.privacy.consent import ConsentStore
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import PiiSpan
from odyssean.services import cv as cv_service
from odyssean.services import privacy as privacy_service
from odyssean.services.store import cv_engine

PERSONA = PERSONAS[0]
runner = CliRunner()


class _NameDetector:
    """Stands in for the GLiNER model: finds the persona's name."""

    name = "fake-names"

    def detect(self, text: str) -> list[PiiSpan]:
        start = text.find(PERSONA.name)
        return (
            [PiiSpan(start=start, end=start + len(PERSONA.name), label="person_name")]
            if (start >= 0)
            else []
        )


@pytest.fixture(scope="module")
def cv_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_persona(PERSONA, tmp_path_factory.mktemp("persona")).pdf


@pytest.fixture
def settings(tmp_path: Path, cv_pdf: Path) -> Settings:
    config = Settings(_env_file=None, data_dir=tmp_path / "data")
    cv_service.add_cv_file(config, cv_pdf)
    return config


def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("network call during privacy preview")

    monkeypatch.setattr(socket, "socket", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(socket, "getaddrinfo", _no_network)


def test_preview_has_no_planted_identifier_and_no_network(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-12: the payload carries no planted identifier and nothing touches the network."""
    _block_network(monkeypatch)
    result = privacy_service.preview_payload(settings, redactor=Redactor([_NameDetector()]))
    assert result.blocked_reason is None
    assert result.text
    folded = result.text.casefold()
    for canary in canaries(PERSONA):
        if canary.kind in {"name", "email", "phone", "postcode", "linkedin"}:
            assert canary.value.casefold() not in folded, canary.kind


def test_preview_flags_a_payload_the_gate_would_block(settings: Settings) -> None:
    """Without a name model the next call would be blocked; preview says so, never silently."""
    result = privacy_service.preview_payload(settings)
    assert result.blocked_reason == "model_missing"
    assert "@" not in result.text


def test_preview_cli_prints_payload(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    _block_network(monkeypatch)
    out = runner.invoke(app, ["privacy", "preview"])
    assert out.exit_code == 0, out.output
    assert PERSONA.email not in out.output
    assert "model_missing" in out.output


def test_status_lists_providers_consent_dates_and_redaction_versions(tmp_path: Path) -> None:
    config = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=True),
    )
    granted = datetime(2026, 12, 1, tzinfo=UTC)
    with cv_engine(config) as engine:
        ConsentStore(engine).grant("gemini", "1", granted)
    status = privacy_service.privacy_status(config)
    by_id = {p.provider: p for p in status.providers}
    assert set(by_id) == {"gemini", "openai", "local"}
    assert by_id["gemini"].flag_allows is True
    assert by_id["gemini"].consent_granted_at == granted
    assert by_id["gemini"].consent_current is True
    assert by_id["openai"].flag_allows is False
    assert by_id["openai"].consent_granted_at is None
    assert status.redactor_version.startswith("redactor-")
    assert status.configured_provider == "none"


def test_status_cli_lists_providers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    out = runner.invoke(app, ["privacy", "status"])
    assert out.exit_code == 0, out.output
    for name in ("gemini", "openai", "local", "redactor-"):
        assert name in out.output
