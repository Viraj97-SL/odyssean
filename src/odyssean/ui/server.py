"""Server guard (FR-31): bind to loopback, refuse anything else without an explicit opt-in."""

from __future__ import annotations

from fastapi import FastAPI

from odyssean.config.settings import LOOPBACK_HOSTS, Settings, UISettings
from odyssean.ui.app import create_app


class BindRefusedError(RuntimeError):
    """The requested address is not loopback and no-auth was not acknowledged."""


def resolve_bind(
    settings: UISettings,
    *,
    host: str | None = None,
    port: int | None = None,
    acknowledged_no_auth: bool = False,
) -> tuple[str, int]:
    """The (host, port) to bind; a non-loopback host needs `--i-understand-no-auth`."""
    chosen = host or settings.host
    allowed = acknowledged_no_auth or (host is None and settings.allow_non_loopback)
    if chosen not in LOOPBACK_HOSTS and not allowed:
        raise BindRefusedError(
            f"refusing to bind {chosen}: the UI has no authentication; "
            "pass --i-understand-no-auth to expose it beyond this machine"
        )
    return chosen, port or settings.port


def _run(app: FastAPI, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="warning", server_header=False)


def serve(
    settings: UISettings,
    *,
    host: str | None = None,
    port: int | None = None,
    acknowledged_no_auth: bool = False,
    app_settings: Settings | None = None,
) -> None:
    bind_host, bind_port = resolve_bind(
        settings, host=host, port=port, acknowledged_no_auth=acknowledged_no_auth
    )
    bound = settings.model_copy(update={"host": bind_host, "port": bind_port})
    _run(create_app(bound, app_settings=app_settings), bind_host, bind_port)
