"""`odyssean ui`: start the local web UI (FR-31). Loopback only unless explicitly acknowledged;
hidden unless `features.cv_matching` is on (FR-37)."""

from __future__ import annotations

from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.config.settings import load_settings


def ui(
    host: Annotated[str | None, typer.Option("--host", help="Address (default 127.0.0.1).")] = None,
    port: Annotated[int | None, typer.Option("--port", min=1, max=65535, help="Port.")] = None,
    i_understand_no_auth: Annotated[
        bool,
        typer.Option(
            "--i-understand-no-auth",
            help="Allow a non-loopback host. The UI has no login: anyone who can reach it "
            "can read your CV.",
        ),
    ] = False,
) -> None:
    """Serve the local UI (CV, profile, matches, privacy). Stop it with Ctrl+C."""
    from odyssean.ui.server import BindRefusedError, resolve_bind, serve

    settings = load_settings()
    try:
        bind_host, bind_port = resolve_bind(
            settings.ui, host=host, port=port, acknowledged_no_auth=i_understand_no_auth
        )
    except BindRefusedError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    typer.echo(f"serving the UI at http://{bind_host}:{bind_port}/ (Ctrl+C to stop)")
    serve(
        settings.ui,
        host=bind_host,
        port=bind_port,
        acknowledged_no_auth=i_understand_no_auth,
        app_settings=settings,
    )
