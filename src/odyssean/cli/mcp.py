"""`odyssean mcp serve`: the read-only MCP server (SPEC-005 FR-47, FR-48).

The MCP SDK is an optional extra and is imported only inside the command body, so every other
command, the weekly snapshot path and CLI start-up never load it (FR-51, NFR-6).
"""

from __future__ import annotations

import anyio
import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.config.settings import load_settings
from odyssean.domain.errors import ConfigurationError

mcp_app = typer.Typer(help="Read-only MCP server over the job database.", no_args_is_help=True)

MISSING_EXTRA = "the MCP server needs the extra: `uv sync --extra mcp` (or `uv run --extra mcp`)"


@mcp_app.command("serve")
def mcp_serve() -> None:
    """Serve the three read-only tools on stdio (stdout is the protocol; logs go to stderr)."""
    try:
        from odyssean.mcp.db import open_readonly_engine
        from odyssean.mcp.server import serve_stdio
    except ImportError as exc:
        typer.echo(f"error: {MISSING_EXTRA}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
    try:
        engine = open_readonly_engine(load_settings())
        try:
            anyio.run(serve_stdio, engine)
        finally:
            engine.dispose()
    except ConfigurationError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_HARD_FAILURE) from exc
