"""Guards for the optional HTTP transport (FR-48, T-64): loopback bind, Host and Origin checks.

No SDK import: the SDK's `TransportSecuritySettings` is built in `odyssean.mcp.server` from the
allow-lists returned here.
"""

from __future__ import annotations

import ipaddress
from typing import Final

from odyssean.domain.errors import ConfigurationError

LOOPBACK_NAMES: Final = ("127.0.0.1", "localhost", "::1")
DEFAULT_HTTP_HOST: Final = "127.0.0.1"
DEFAULT_HTTP_PORT: Final = 8765
HTTP_PATH: Final = "/mcp"
_REFUSED: Final = "the MCP HTTP transport binds loopback only, not {host!r}"


def validate_bind_host(host: str) -> str:
    """Return `host` when it is a loopback address; refuse everything else."""
    if host == "localhost":
        return host
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ConfigurationError(
            f"the MCP HTTP transport binds loopback only, not {host!r}"
        ) from exc
    if not address.is_loopback:
        raise ConfigurationError(_REFUSED.format(host=host))
    return host


def allowed_hosts(port: int) -> list[str]:
    """Host header values accepted for `port` (exact port, no wildcards)."""
    return [f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"]


def allowed_origins(port: int) -> list[str]:
    """Origin header values accepted for `port` (a request without Origin is not a browser)."""
    return [f"http://{host}" for host in allowed_hosts(port)]
