"""FR-31, FR-32, C73 wiring: `odyssean ui` binds loopback only and needs the opt-in otherwise."""

import os

import pytest
from typer.testing import CliRunner

from odyssean.cli import EXIT_HARD_FAILURE, app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: pytest.TempPathFactory) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(str(tmp_path))
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")


def test_ui_command_serves_on_loopback_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-31: with no options the server is asked for 127.0.0.1:8765."""
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(
        "odyssean.ui.server._run", lambda _app, host, port: calls.append((host, port))
    )
    result = runner.invoke(app, ["ui"])
    assert result.exit_code == 0, result.output
    assert calls == [("127.0.0.1", 8765)]
    assert "127.0.0.1:8765" in result.output


def test_ui_refuses_non_loopback_without_acknowledgement(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-31: `--host 0.0.0.0` alone is refused; the flag lets it through."""
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(
        "odyssean.ui.server._run", lambda _app, host, port: calls.append((host, port))
    )
    refused = runner.invoke(app, ["ui", "--host", "0.0.0.0"])  # noqa: S104
    assert refused.exit_code == EXIT_HARD_FAILURE
    assert "--i-understand-no-auth" in refused.output
    assert calls == []
    allowed = runner.invoke(app, ["ui", "--host", "0.0.0.0", "--i-understand-no-auth"])  # noqa: S104
    assert allowed.exit_code == 0, allowed.output
    assert calls == [("0.0.0.0", 8765)]  # noqa: S104


def test_ui_hidden_when_matching_flag_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-37: the ui command is gated like the other CV commands."""
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "false")
    assert runner.invoke(app, ["ui"]).exit_code != 0
