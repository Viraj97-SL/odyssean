"""`odyssean mcp serve`: the read-only MCP server (SPEC-005 FR-47, FR-48).

The MCP SDK is an optional extra and is imported only inside the command body, so every other
command, the weekly snapshot path and CLI start-up never load it (FR-51, NFR-6).
"""

from __future__ import annotations

from functools import partial
from typing import Annotated

import anyio
import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.config.settings import load_settings
from odyssean.domain.errors import ConfigurationError

mcp_app = typer.Typer(help="Read-only MCP server over the job database.", no_args_is_help=True)

# Mirrors odyssean.mcp.guards (not imported here so CLI start-up never loads the mcp package).
HTTP_HOST = "127.0.0.1"
HTTP_PORT = 8765
MISSING_EXTRA = "the MCP server needs the extra: `uv sync --extra mcp` (or `uv run --extra mcp`)"


@mcp_app.command("serve")
def mcp_serve(
    http: Annotated[
        bool, typer.Option("--http", help="Serve Streamable HTTP on loopback instead of stdio.")
    ] = False,
    host: Annotated[str, typer.Option(help="Loopback address for --http.")] = HTTP_HOST,
    port: Annotated[int, typer.Option(min=1, max=65535, help="Port for --http.")] = HTTP_PORT,
) -> None:
    """Serve the three read-only tools (stdio by default; stdout is the protocol)."""
    try:
        from odyssean.mcp.guards import validate_bind_host

        if http:
            validate_bind_host(host)
        from odyssean.mcp.db import open_readonly_engine
        from odyssean.mcp.server import serve_http, serve_stdio
    except ImportError as exc:
        typer.echo(f"error: {MISSING_EXTRA}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    except ConfigurationError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    try:
        engine = open_readonly_engine(load_settings())
        try:
            if http:
                anyio.run(partial(serve_http, engine, host=host, port=port))
            else:
                anyio.run(serve_stdio, engine)
        finally:
            engine.dispose()
    except ConfigurationError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
