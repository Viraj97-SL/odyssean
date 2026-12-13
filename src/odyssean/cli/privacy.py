"""`odyssean privacy`: status and preview (FR-12). A thin wrapper over
`odyssean.services.privacy`; hidden unless `features.cv_matching` is on (FR-37)."""

from __future__ import annotations

from typing import Annotated

import httpx
import typer

from odyssean.cli.cv_errors import exit_on_domain_error
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.config.settings import load_settings
from odyssean.privacy.consent import ConsentText
from odyssean.privacy.model_fetch import ModelFetchError, fetch_model, load_catalogue
from odyssean.privacy.model_manifest import ModelIntegrityError
from odyssean.services import privacy as privacy_service

privacy_app = typer.Typer(
    help="Consent, redaction and what would be sent to a model.", no_args_is_help=True
)

models_app = typer.Typer(help="Download redaction models (explicit only).", no_args_is_help=True)
privacy_app.add_typer(models_app, name="models")

CvIdOption = Annotated[str | None, typer.Option("--cv-id", help="CV id (default: the latest).")]


@privacy_app.command("status")
def privacy_status() -> None:
    """Providers, whether each is allowed, consent dates and the redaction version."""
    status = privacy_service.privacy_status(load_settings())
    typer.echo(f"configured provider: {status.configured_provider}")
    typer.echo(f"redaction: {status.redactor_version}")
    for model in status.models:
        typer.echo(f"model: {model.model_id}@{model.revision} ({model.licence}), verified")
    if not status.models:
        typer.echo("model: none installed (names are not redacted; see `privacy models fetch`)")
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


def _ask_consent(text: ConsentText) -> bool:
    typer.echo(text.body)
    if text.sent:
        typer.echo("will be sent: " + "; ".join(text.sent))
    if text.not_sent:
        typer.echo("will not be sent: " + "; ".join(text.not_sent))
    return typer.confirm(f"Allow {text.provider} to receive your redacted CV text?", default=False)


@privacy_app.command("consent")
def privacy_consent(
    provider: Annotated[str, typer.Argument(help="A cloud provider id from `privacy status`.")],
) -> None:
    """Show what would be sent and record your consent (asks interactively; exit 3 on no)."""
    with exit_on_domain_error():
        granted = privacy_service.grant_consent(load_settings(), provider, prompt=_ask_consent)
    typer.echo(
        f"consent recorded for {provider}." if granted else f"{provider}: already consented."
    )


@privacy_app.command("revoke")
def privacy_revoke(
    provider: Annotated[str, typer.Argument(help="A cloud provider id from `privacy status`.")],
) -> None:
    """Withdraw consent; later calls to that provider are refused until you consent again."""
    with exit_on_domain_error():
        count = privacy_service.revoke_consent(load_settings(), provider)
    typer.echo(f"consent revoked for {provider}." if count else f"{provider}: no active consent.")


@models_app.command("fetch")
def models_fetch(
    model_id: Annotated[str, typer.Argument(help="A model id from the pinned manifest.")],
) -> None:
    """Download one model over HTTPS, verify its pinned checksums and install it locally.

    This is the only command that downloads a model; nothing fetches one at run time.
    """
    entry = next((m for m in load_catalogue().models if m.model_id == model_id), None)
    if entry is None:
        typer.echo(f"error: {model_id} is not in the pinned manifest.", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE)
    typer.echo(f"fetching {entry.model_id}@{entry.revision} (licence: {entry.licence}) ...")
    try:
        installed = fetch_model(load_settings(), entry)
    except (ModelFetchError, ModelIntegrityError, httpx.HTTPError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    typer.echo(f"installed and verified: {installed.path}")
