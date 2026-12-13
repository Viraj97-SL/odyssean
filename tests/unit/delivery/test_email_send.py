"""FR-41 (AC-41): email via SMTP and Resend; dry-run default, masked recipients, no real sends."""

from __future__ import annotations

import base64
import json
import logging
import smtplib
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any, ClassVar, Self

import httpx
import pytest
import respx
from pydantic import SecretStr, ValidationError

from odyssean.config.settings import EmailSettings, Settings
from odyssean.delivery import Attachment, OutgoingEmail, mask_address, send_email
from odyssean.domain.errors import ConfigurationError

PNG = b"\x89PNG\r\n\x1a\nfake-chart-bytes"
RECIPIENT = "reader.one@example.org"
SENDER = "reports@example.net"
PASSWORD = "smtp-pass-should-never-leak"
API_KEY = "re_key_should_never_leak"


def _message(**overrides: Any) -> OutgoingEmail:
    fields: dict[str, Any] = {
        "subject": "Weekly snapshot",
        "html": "<p>Hello <b>world</b></p>",
        "text": "Hello world",
        "attachments": [Attachment(filename="chart.png", content=PNG)],
        "recipients": [RECIPIENT, "second@example.org"],
    }
    return OutgoingEmail(**{**fields, **overrides})


def _smtp_config(**overrides: Any) -> EmailSettings:
    base: dict[str, Any] = {
        "transport": "smtp",
        "dry_run": False,
        "sender": SENDER,
        "smtp_host": "smtp.example.net",
        "smtp_username": "user",
        "smtp_password": SecretStr(PASSWORD),
    }
    return EmailSettings(**{**base, **overrides})


def _resend_config(**overrides: Any) -> EmailSettings:
    base: dict[str, Any] = {
        "transport": "resend",
        "dry_run": False,
        "sender": SENDER,
        "resend_api_key": SecretStr(API_KEY),
    }
    return EmailSettings(**{**base, **overrides})


class FakeSMTP:
    """Records the conversation instead of opening a socket."""

    instances: ClassVar[list[FakeSMTP]] = []
    fail_with: ClassVar[Exception | None] = None

    def __init__(self, host: str, port: int, timeout: float = 0, **kwargs: Any) -> None:
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls: list[str] = []
        self.sent: list[EmailMessage] = []
        self.sent_to: list[str] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append("quit")

    def starttls(self, **kwargs: Any) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append("login")
        if FakeSMTP.fail_with is not None:
            raise FakeSMTP.fail_with

    def send_message(
        self, msg: EmailMessage, to_addrs: list[str] | None = None, **kw: Any
    ) -> dict[str, Any]:
        self.calls.append("send")
        self.sent.append(msg)
        self.sent_to = list(to_addrs or [])
        return {}


class FakeSMTPSSL(FakeSMTP):
    pass


@pytest.fixture(autouse=True)
def _fake_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSMTP.instances = []
    FakeSMTP.fail_with = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)


def test_defaults_are_dry_run() -> None:
    """AC-41: nothing is sent unless dry_run is switched off explicitly."""
    assert Settings(_env_file=None).email.dry_run is True
    assert EmailSettings().dry_run is True


def test_dry_run_sends_nothing_and_records_result() -> None:
    result = send_email(_message(), EmailSettings(sender=SENDER, smtp_host="smtp.example.net"))
    assert result.status == "dry_run"
    assert result.recipient_count == 2
    assert result.attachment_count == 1
    assert FakeSMTP.instances == []


def test_dry_run_does_not_need_credentials() -> None:
    assert send_email(_message(), EmailSettings()).status == "dry_run"


def test_recipients_are_masked_in_result_and_logs(caplog: pytest.LogCaptureFixture) -> None:
    """AC-41, T-15: the full address appears in neither the result nor the logs."""
    caplog.set_level(logging.DEBUG)
    result = send_email(_message(), _smtp_config())
    dumped = result.model_dump_json()
    assert RECIPIENT not in dumped
    assert "reader.one" not in dumped
    assert RECIPIENT not in caplog.text
    assert "example.org" not in caplog.text or "r***@" in caplog.text
    assert result.recipients_masked[0] == mask_address(RECIPIENT)


def test_mask_address_keeps_only_a_hint() -> None:
    assert mask_address("reader.one@example.org") == "r***@e***.org"
    assert mask_address("a@b.co") == "a***@b***.co"
    assert "@" not in mask_address("not-an-address")


def test_smtp_starttls_flow_and_mime_structure() -> None:
    result = send_email(_message(), _smtp_config())
    assert result.status == "sent"
    assert result.transport == "smtp"
    server = FakeSMTP.instances[0]
    assert (server.host, server.port) == ("smtp.example.net", 587)
    assert server.calls[:3] == ["starttls", "login", "send"]
    assert server.sent_to == [RECIPIENT, "second@example.org"]
    parsed = message_from_bytes(server.sent[0].as_bytes(), policy=policy.default)
    assert parsed["Subject"] == "Weekly snapshot"
    assert parsed["From"] == SENDER
    assert parsed.get_body(preferencelist=("plain",)).get_content().strip() == "Hello world"  # type: ignore[union-attr]
    assert "<b>world</b>" in parsed.get_body(preferencelist=("html",)).get_content()  # type: ignore[union-attr]
    attachments = list(parsed.iter_attachments())
    assert [a.get_filename() for a in attachments] == ["chart.png"]
    assert attachments[0].get_content_type() == "image/png"
    assert attachments[0].get_content() == PNG


def test_smtp_ssl_uses_smtp_ssl_and_no_starttls() -> None:
    send_email(_message(), _smtp_config(smtp_security="ssl", smtp_port=465))
    server = FakeSMTP.instances[0]
    assert isinstance(server, FakeSMTPSSL)
    assert "starttls" not in server.calls
    assert server.port == 465


def test_smtp_failure_is_recorded_without_leaking_secrets() -> None:
    FakeSMTP.fail_with = smtplib.SMTPAuthenticationError(535, f"bad login {PASSWORD}".encode())
    result = send_email(_message(), _smtp_config())
    assert result.status == "failed"
    assert result.error is not None
    assert PASSWORD not in result.model_dump_json()
    assert RECIPIENT not in result.model_dump_json()


def test_smtp_network_error_is_recorded() -> None:
    FakeSMTP.fail_with = ConnectionRefusedError("refused")
    assert send_email(_message(), _smtp_config()).status == "failed"


@pytest.mark.parametrize(
    "config",
    [
        EmailSettings(
            dry_run=False, smtp_host="h", smtp_username="u", smtp_password=SecretStr("p")
        ),
        EmailSettings(dry_run=False, sender=SENDER),  # no host
        EmailSettings(dry_run=False, sender=SENDER, smtp_host="h", smtp_username="u"),
        EmailSettings(dry_run=False, sender=SENDER, transport="resend"),
    ],
)
def test_live_send_with_incomplete_config_raises(config: EmailSettings) -> None:
    with pytest.raises(ConfigurationError):
        send_email(_message(), config)
    assert FakeSMTP.instances == []


@respx.mock
def test_resend_posts_json_with_bearer_and_attachment() -> None:
    route = respx.post("https://api.resend.com/emails").mock(
        return_value=httpx.Response(200, json={"id": "msg_123"})
    )
    result = send_email(_message(), _resend_config())
    assert result.status == "sent"
    assert result.transport == "resend"
    assert result.message_id == "msg_123"
    request = route.calls.last.request
    assert request.headers["authorization"] == f"Bearer {API_KEY}"
    body = json.loads(request.content)
    assert body["from"] == SENDER
    assert body["to"] == [RECIPIENT, "second@example.org"]
    assert body["subject"] == "Weekly snapshot"
    assert body["html"].startswith("<p>")
    assert body["text"] == "Hello world"
    assert base64.b64decode(body["attachments"][0]["content"]) == PNG
    assert body["attachments"][0]["filename"] == "chart.png"
    assert API_KEY not in result.model_dump_json()


@respx.mock
def test_resend_http_error_is_recorded_without_body_or_key() -> None:
    respx.post("https://api.resend.com/emails").mock(
        return_value=httpx.Response(403, json={"message": f"bad key {API_KEY} for {RECIPIENT}"})
    )
    result = send_email(_message(), _resend_config())
    assert result.status == "failed"
    assert "403" in (result.error or "")
    assert API_KEY not in result.model_dump_json()
    assert RECIPIENT not in result.model_dump_json()


@respx.mock
def test_resend_transport_error_is_recorded() -> None:
    respx.post("https://api.resend.com/emails").mock(side_effect=httpx.ConnectError("down"))
    assert send_email(_message(), _resend_config()).status == "failed"


@respx.mock
def test_resend_dry_run_makes_no_request() -> None:
    route = respx.post("https://api.resend.com/emails")
    assert send_email(_message(), _resend_config(dry_run=True)).status == "dry_run"
    assert not route.called


def test_dry_run_override_argument_wins() -> None:
    result = send_email(_message(), _smtp_config(), dry_run=True)
    assert result.status == "dry_run"
    assert FakeSMTP.instances == []


def test_secrets_are_redacted_in_settings_display() -> None:
    from odyssean.config.settings import render_config

    shown = render_config(Settings(_env_file=None, email=_smtp_config()))
    assert PASSWORD not in shown


@pytest.mark.parametrize(
    "overrides",
    [
        {"recipients": []},
        {"recipients": ["not-an-address"]},
        {"recipients": ["a@b.co\r\nBcc: x@y.zz"]},
        {"subject": "hi\r\nBcc: x@y.zz"},
        {"subject": ""},
    ],
)
def test_outgoing_email_rejects_bad_input(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _message(**overrides)


def test_attachment_must_be_png_and_safe_filename() -> None:
    with pytest.raises(ValidationError):
        Attachment(filename="../evil.png", content=PNG)
    with pytest.raises(ValidationError):
        Attachment(filename="x.png", content=b"")


def test_recipients_default_from_settings() -> None:
    """Recipients configured as a comma-separated list are used when the message has none."""
    config = _smtp_config(recipients="a@example.org, b@example.org")
    assert config.recipient_list == ["a@example.org", "b@example.org"]
