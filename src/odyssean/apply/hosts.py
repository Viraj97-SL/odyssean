"""Host constants and normalisation shared by settings and the allowlist (FR-1)."""

from __future__ import annotations

import re
from typing import Final

FLOOR_HOSTS: Final[tuple[str, ...]] = (
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "jobs.lever.co",
    "jobs.ashbyhq.com",
)
# Hard-blocked registrable domains: these and every subdomain, not overridable by config.
HARD_BLOCKED_DOMAINS: Final[tuple[str, ...]] = ("linkedin.com", "indeed.com")

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOSTNAME = re.compile(rf"^{_LABEL}(?:\.{_LABEL})+$")


def normalise_host(host: str) -> str:
    """Lower-case a hostname and drop one trailing root dot."""
    host = host.strip().lower()
    return host[:-1] if host.endswith(".") else host


def is_valid_hostname(host: str) -> bool:
    """True for a bare ASCII DNS name with at least two labels (no scheme, port, path, wildcard)."""
    return bool(_HOSTNAME.fullmatch(host))


def is_hard_blocked(host: str) -> bool:
    """True when `host` is a hard-blocked domain or any subdomain of one."""
    host = normalise_host(host)
    return any(host == d or host.endswith(f".{d}") for d in HARD_BLOCKED_DOMAINS)
