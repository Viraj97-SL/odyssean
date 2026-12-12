"""Resend transport over httpx (https://resend.com/docs/api-reference/emails/send-email)."""

from __future__ import annotations

import base64
from typing import Any

import httpx

from atalanta.config.settings import EmailSettings
from atalanta.delivery.models import OutgoingEmail


def _payload(message: OutgoingEmail, sender: str) -> dict[str, Any]:
    return {
        "from": sender,
        "to": message.recipients,
        "subject": message.subject,
        "html": message.html,
        "text": message.text,
        "attachments": [
            {
                "filename": a.filename,
                "content": base64.b64encode(a.content).decode("ascii"),
                "content_type": "image/png",
            }
            for a in message.attachments
        ],
    }


def send_resend(message: OutgoingEmail, config: EmailSettings, sender: str) -> str | None:
    """POST the email; returns Resend's message id. Raises `httpx.HTTPError` on failure."""
    assert config.resend_api_key is not None  # noqa: S101 - checked by validate_live_config
    url = f"{config.resend_base_url.rstrip('/')}/emails"
    headers = {"Authorization": f"Bearer {config.resend_api_key.get_secret_value()}"}
    with httpx.Client(timeout=config.timeout_seconds) as client:
        response = client.post(url, json=_payload(message, sender), headers=headers)
        response.raise_for_status()
        body = response.json()
    message_id = body.get("id") if isinstance(body, dict) else None
    return message_id if isinstance(message_id, str) else None
