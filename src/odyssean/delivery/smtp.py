"""SMTP transport on the standard library (STARTTLS or implicit SSL)."""

from __future__ import annotations

import smtplib
import ssl

from odyssean.config.settings import EmailSettings
from odyssean.delivery.mime import build_mime
from odyssean.delivery.models import OutgoingEmail


def send_smtp(message: OutgoingEmail, config: EmailSettings, sender: str) -> None:
    """Send over SMTP; raises `smtplib.SMTPException` or `OSError` on failure."""
    assert config.smtp_host is not None  # noqa: S101 - checked by validate_live_config
    mime = build_mime(message, sender)
    context = ssl.create_default_context()
    host, port, timeout = config.smtp_host, config.smtp_port, config.timeout_seconds
    if config.smtp_security == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
    with server:
        if config.smtp_security == "starttls":
            server.starttls(context=context)
        if config.smtp_username and config.smtp_password:
            server.login(config.smtp_username, config.smtp_password.get_secret_value())
        server.send_message(mime, to_addrs=message.recipients)
