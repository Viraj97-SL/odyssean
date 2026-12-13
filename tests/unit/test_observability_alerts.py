"""SPEC-004 FR-16: the failure alert email, off by default, free of URLs and messages."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from pydantic import SecretStr

from odyssean.config.settings import EmailSettings, Settings
from odyssean.delivery.models import OutgoingEmail, SendResult
from odyssean.observability import alerts
from odyssean.observability.alerts import FailureAlerter, Problem, build_alert
from odyssean.observability.observer import Observability

PROBLEMS = [
    Problem("source", "greenhouse", "failed", "SourceUnavailable"),
    Problem("stage", "dedup", "failed", "OperationalError"),
]


def test_alert_names_the_run_status_and_error_types() -> None:
    message = build_alert("abc123def456789", "degraded", PROBLEMS, ["ops@example.com"])
    assert message.subject == "[Odyssean] run abc123def456 degraded"
    assert "source greenhouse: failed (SourceUnavailable)" in message.text
    assert "stage dedup: failed (OperationalError)" in message.text
    assert "odyssean runs show abc123def456789" in message.text
    assert "<li>source greenhouse: failed (SourceUnavailable)</li>" in message.html


def test_alert_html_escapes_names() -> None:
    message = build_alert(
        "r1", "failed", [Problem("source", "<b>x</b>", "failed")], ["a@example.com"]
    )
    assert "<b>x</b>" not in message.html
    assert "&lt;b&gt;x&lt;/b&gt;" in message.html


def _capture(monkeypatch: pytest.MonkeyPatch, status: str = "sent") -> list[Any]:
    sent: list[Any] = []

    def fake(message: OutgoingEmail, config: EmailSettings, *, dry_run: bool | None = None) -> Any:
        sent.append((message, dry_run))
        return SendResult(
            status=status,
            transport="smtp",
            recipients_masked=[],
            recipient_count=1,
            attachment_count=0,
            error="SMTPException" if status == "failed" else None,
        )

    monkeypatch.setattr(alerts, "send_email", fake)
    return sent


def test_alert_is_sent_for_real_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _capture(monkeypatch)
    FailureAlerter(EmailSettings(recipients="ops@example.com")).alert("r1", "failed", PROBLEMS)
    [(message, dry_run)] = sent
    assert message.recipients == ["ops@example.com"]
    assert dry_run is False  # enabling the setting is the consent to send


def test_no_recipients_warns_and_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sent = _capture(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="odyssean.observability"):
        FailureAlerter(EmailSettings()).alert("r1", "failed", PROBLEMS)
    assert sent == []
    assert "ODYSSEAN_EMAIL_RECIPIENTS" in caplog.text


def test_a_send_failure_is_logged_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _capture(monkeypatch, status="failed")
    with caplog.at_level(logging.WARNING, logger="odyssean.observability"):
        FailureAlerter(EmailSettings(recipients="ops@example.com")).alert("r1", "failed", PROBLEMS)
    assert "alert send failed" in caplog.text


def test_missing_email_configuration_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    """No sender or SMTP host: `send_email` raises ConfigurationError; the alerter absorbs it."""
    with caplog.at_level(logging.WARNING, logger="odyssean.observability"):
        FailureAlerter(EmailSettings(recipients="ops@example.com")).alert("r1", "failed", PROBLEMS)
    assert "alert not sent" in caplog.text
    assert caplog.records[0].error_type == "ConfigurationError"  # type: ignore[attr-defined]


def test_alerts_and_pings_are_off_by_default() -> None:
    obs = Observability.from_settings(Settings(_env_file=None), {})
    assert obs.alerter is None
    assert obs.pinger is None


def test_settings_turn_them_on() -> None:
    settings = Settings(
        _env_file=None,
        alert_on_failure=True,
        healthcheck_url=SecretStr("https://hc.example.test/ping/x"),
    )
    obs = Observability.from_settings(settings, {})
    assert obs.alerter is not None
    assert obs.pinger is not None


def test_the_healthcheck_url_is_redacted_in_config_show() -> None:
    from odyssean.config.settings import render_config

    settings = Settings(_env_file=None, healthcheck_url=SecretStr("https://hc.example.test/ping/x"))
    assert "hc.example.test" not in render_config(settings)
