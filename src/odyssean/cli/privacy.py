"""`odyssean privacy`: status and preview (FR-12). A thin wrapper over
`odyssean.services.privacy`; hidden unless `features.cv_matching` is on (FR-37)."""

from __future__ import annotations

from typing import Annotated

import typer

from odyssean.cli.cv_errors import exit_on_domain_error
from odyssean.config.settings import load_settings
from odyssean.services import privacy as privacy_service

privacy_app = typer.Typer(
    help="Consent, redaction and what would be sent to a model.", no_args_is_help=True
)

CvIdOption = Annotated[str | None, typer.Option("--cv-id", help="CV id (default: the latest).")]


@privacy_app.command("status")
def privacy_status() -> None:
    """Providers, whether each is allowed, consent dates and the redaction version."""
    status = privacy_service.privacy_status(load_settings())
    typer.echo(f"configured provider: {status.configured_provider}")
    typer.echo(f"redaction: {status.redactor_version}")
    for p in status.providers:
        consent = "n/a (local)" if p.kind == "local" else "none"
        if p.kind == "cloud" and p.consent_granted_at is not None:
            current = "current" if p.consent_current else "text changed, will ask again"
            consent = f"{p.consent_granted_at:%Y-%m-%d} ({current})"
        allowed = "yes" if p.flag_allows else "no"
        typer.echo(
            f"{p.provider} [{p.kind}] config allows: {allowed}; "
            f"consent text v{p.consent_text_version}; consent: {consent}"
        )


@privacy_app.command("preview")
def privacy_preview(cv_id: CvIdOption = None) -> None:
    """Show the exact redacted payload the next call would send. Sends nothing."""
    with exit_on_domain_error():
        result = privacy_service.preview_payload(load_settings(), cv_id)
    typer.echo(result.text)
    destination = "local endpoint" if result.local else result.provider
    typer.echo(f"\ndestination: {destination}; redaction: {result.redactor_version}")
    typer.echo(f"redactions: {result.counts or 'none'}")
    if result.blocked_reason:
        kinds = f" ({', '.join(result.blocked_kinds)})" if result.blocked_kinds else ""
        typer.echo(f"blocked: {result.blocked_reason}{kinds}; a real call would be refused.")
