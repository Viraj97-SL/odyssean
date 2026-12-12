"""Exact-host allowlist and apply-URL classification (FR-1; AC-1).

Matching is on the parsed, normalised host and nothing else: no suffix or substring matching, no
subdomain wildcards. Any URL that browsers and Python parsers could read differently (backslashes,
userinfo, percent-encoding in the authority, non-ASCII, whitespace) is refused outright.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

from atalanta.apply.hosts import is_hard_blocked, normalise_host

MANUAL_LABEL: Final = "apply manually"
HTTPS_PORT: Final = 443
LOCALHOSTS: Final = frozenset({"127.0.0.1", "localhost"})
_MIN_PRINTABLE: Final = 0x21
_MAX_PRINTABLE: Final = 0x7E


def _is_clean(url: str) -> bool:
    """Printable ASCII only, no whitespace or controls, no backslash."""
    return (
        bool(url)
        and all(_MIN_PRINTABLE <= ord(c) <= _MAX_PRINTABLE for c in url)
        and ("\\" not in url)
    )


@dataclass(frozen=True)
class ParsedUrl:
    scheme: str
    host: str
    port: int | None


def parse_url(url: str) -> ParsedUrl | None:
    """Parse an absolute http(s) URL strictly; `None` for anything ambiguous or malformed."""
    if not _is_clean(url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname
    if parts.scheme not in {"http", "https"} or not host:
        return None
    if "@" in parts.netloc or "%" in parts.netloc:
        return None
    return ParsedUrl(parts.scheme, normalise_host(host), port)


def host_of(url: str) -> str | None:
    """The normalised host of an unambiguous http(s) URL, else `None`."""
    parsed = parse_url(url)
    return parsed.host if parsed else None


class Allowlist:
    """Exact-host allowlist. Hard-blocked domains can never be members (FR-1)."""

    def __init__(self, hosts: Iterable[str], *, localhost_harness: bool = False) -> None:
        normalised = frozenset(normalise_host(h) for h in hosts)
        blocked = sorted(h for h in normalised if is_hard_blocked(h))
        if blocked:
            raise ValueError(f"hard-blocked hosts cannot be allowlisted: {blocked}")
        self._hosts = normalised
        self._localhost_harness = localhost_harness

    @property
    def is_localhost_harness(self) -> bool:
        return self._localhost_harness

    @property
    def hosts(self) -> frozenset[str]:
        return self._hosts

    def permits(self, url: str) -> bool:
        parsed = parse_url(url)
        if parsed is None or is_hard_blocked(parsed.host):
            return False
        if self._localhost_harness and parsed.host in LOCALHOSTS:
            return True
        return (
            parsed.scheme == "https"
            and parsed.port in {None, HTTPS_PORT}
            and parsed.host in self._hosts
        )


@dataclass(frozen=True)
class ApplyClassification:
    url: str | None
    host: str | None
    automatable: bool
    hard_blocked: bool
    reason: str

    @property
    def label(self) -> str:
        return "automatable" if self.automatable else MANUAL_LABEL


def classify_apply_url(url: str | None, allowlist: Allowlist) -> ApplyClassification:
    """Classify `Job.apply_url` as automatable or 'apply manually' (the link is kept)."""
    if not url:
        return ApplyClassification(url, None, False, False, "no apply URL")
    host = host_of(url)
    blocked = host is not None and is_hard_blocked(host)
    if blocked:
        return ApplyClassification(url, host, False, True, "hard-blocked site")
    if allowlist.permits(url):
        return ApplyClassification(url, host, True, False, "allowlisted host")
    return ApplyClassification(url, host, False, False, "host is not on the apply allowlist")
