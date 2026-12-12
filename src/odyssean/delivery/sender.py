"""Send an `OutgoingEmail`: dry-run by default, masked recipients, result recorded (FR-41)."""

from __future__ import annotations

import logging
import smtplib

import httpx

from odyssean.config.settings import EmailSettings
from odyssean.delivery.models import OutgoingEmail, SendResult, mask_address
from odyssean.delivery.resend import send_resend
from odyssean.delivery.smtp import send_smtp
from odyssean.domain.errors import ConfigurationError

logger = logging.getLogger(__name__)


def validate_live_config(config: EmailSettings) -> str:
    """Return the sender address, or raise `ConfigurationError` naming what is missing."""
    if not config.sender:
        raise ConfigurationError("email: ODYSSEAN_EMAIL_SENDER is required to send")
    if config.transport == "resend":
        if config.resend_api_key is None:
            raise ConfigurationError("email: ODYSSEAN_EMAIL_RESEND_API_KEY is required")
    else:
        if not config.smtp_host:
            raise ConfigurationError("email: ODYSSEAN_EMAIL_SMTP_HOST is required")
        if bool(config.smtp_username) != (config.smtp_password is not None):
            raise ConfigurationError("email: SMTP username and password must be set together")
    return config.sender


def _failure_text(exc: Exception) -> str:
    """A short reason that never includes server or response text (it may echo secrets)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Resend returned HTTP {exc.response.status_code}"
    return type(exc).__name__


def _dispatch(message: OutgoingEmail, config: EmailSettings, sender: str) -> str | None:
    if config.transport == "resend":
        return send_resend(message, config, sender)
    send_smtp(message, config, sender)
    return None


def send_email(
    message: OutgoingEmail, config: EmailSettings, *, dry_run: bool | None = None
) -> SendResult:
    """Send (or, in dry-run, only describe) `message`.

    `dry_run` overrides the config when given. Missing credentials raise
    `ConfigurationError`; transport failures are returned as a `failed` result.
    """
    effective_dry_run = config.dry_run if dry_run is None else dry_run
    masked = [mask_address(address) for address in message.recipients]
    fields = {
        "transport": config.transport,
        "recipients_masked": masked,
        "recipient_count": len(masked),
        "attachment_count": len(message.attachments),
    }
    if effective_dry_run:
        logger.info("email dry run, nothing sent", extra={**fields, "subject": message.subject})
        return SendResult(status="dry_run", **fields)
    sender = validate_live_config(config)
    try:
        message_id = _dispatch(message, config, sender)
    except (smtplib.SMTPException, httpx.HTTPError, OSError) as exc:
        reason = _failure_text(exc)
        logger.warning("email send failed", extra={**fields, "error": reason})
        return SendResult(status="failed", error=reason, **fields)
    logger.info("email sent", extra=fields)
    return SendResult(status="sent", message_id=message_id, **fields)
