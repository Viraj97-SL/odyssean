"""Failure alert email for a failed or degraded run (SPEC-004 FR-16).

Built from run ids, statuses and error *types* only: no URLs, error messages, posting text or
addresses reach the body. It is sent through the existing delivery settings and only when
`ODYSSEAN_ALERT_ON_FAILURE` is on. Turning the setting on is the consent to send: unlike the
snapshot email, the alert is not held back by `email.dry_run`. A failure to send is logged.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Sequence
from dataclasses import dataclass

from odyssean.config.settings import EmailSettings
from odyssean.delivery.models import OutgoingEmail
from odyssean.delivery.sender import send_email
from odyssean.domain.errors import ConfigurationError

logger = logging.getLogger("odyssean.observability")


@dataclass(frozen=True)
class Problem:
    """One thing that went wrong: a source or a stage, with its status and error type."""

    kind: str  # "source", "stage" or "step"
    name: str
    status: str
    error_type: str | None = None

    def line(self) -> str:
        detail = f" ({self.error_type})" if self.error_type else ""
        return f"{self.kind} {self.name}: {self.status}{detail}"


def build_alert(
    run_id: str, status: str, problems: Sequence[Problem], recipients: Sequence[str]
) -> OutgoingEmail:
    """The alert message: what failed, and where to look."""
    lines = [f"Run {run_id} finished {status}.", ""]
    lines.extend(p.line() for p in problems)
    lines.extend(["", f"Details: odyssean runs show {run_id}"])
    text = "\n".join(lines)
    items = "".join(f"<li>{html.escape(p.line())}</li>" for p in problems)
    page = (
        f"<p>Run <code>{html.escape(run_id)}</code> finished <b>{html.escape(status)}</b>.</p>"
        f"<ul>{items}</ul><p>Details: <code>odyssean runs show {html.escape(run_id)}</code></p>"
    )
    return OutgoingEmail(
        subject=f"[Odyssean] run {run_id[:12]} {status}",
        html=page,
        text=text,
        recipients=list(recipients),
    )


class FailureAlerter:
    """Sends alerts through the configured email settings."""

    def __init__(self, email: EmailSettings) -> None:
        self._email = email

    def alert(self, run_id: str, status: str, problems: Sequence[Problem]) -> None:
        recipients = self._email.recipient_list
        if not recipients:
            logger.warning("alert not sent: ODYSSEAN_EMAIL_RECIPIENTS is empty")
            return
        try:
            result = send_email(
                build_alert(run_id, status, problems, recipients), self._email, dry_run=False
            )
        except (ConfigurationError, ValueError) as exc:
            logger.warning("alert not sent", extra={"error_type": type(exc).__name__})
            return
        if result.status == "failed":
            logger.warning("alert send failed", extra={"error": result.error})
