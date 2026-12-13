"""Canonical URLs (FR-16): one stable form per posting link so duplicates collapse.

Rules: http(s) only, https, lower-case host, default ports and credentials dropped, tracking
parameters removed, query sorted, trailing slash and fragment dropped (hash-routing fragments
that start with "/" are kept because they identify the page).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_MAX_URL_CHARS: Final = 2048
_DEFAULT_PORTS: Final = frozenset({80, 443})
_TRACKING_PARAMS: Final = frozenset(
    {
        "gclid", "dclid", "fbclid", "msclkid", "yclid", "igshid", "mc_cid", "mc_eid",
        "gh_src", "lever-source", "lever-origin", "lever-via", "trk", "trkid",
    }
)  # fmt: skip
_TRACKING_PREFIXES: Final = ("utm_",)


def _is_tracking(name: str) -> bool:
    lowered = name.lower()
    return lowered in _TRACKING_PARAMS or lowered.startswith(_TRACKING_PREFIXES)


def _netloc(host: str, port: int | None) -> str:
    shown = f"[{host}]" if ":" in host else host
    return shown if port is None or port in _DEFAULT_PORTS else f"{shown}:{port}"


def canonical_url(url: str) -> str:
    """Return the canonical form of an http(s) URL; raises ValueError if it is unusable."""
    text = url.strip()
    if not text or len(text) > _MAX_URL_CHARS:
        raise ValueError("unusable url: empty or too long")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise ValueError("unusable url: cannot be parsed") from exc
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("unusable url: needs an http(s) scheme and a host")
    query = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _is_tracking(k)
    )
    fragment = parts.fragment if parts.fragment.startswith("/") else ""
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", _netloc(parts.hostname, port), path, urlencode(query), fragment))


def dedupe_urls(urls: Iterable[str]) -> list[str]:
    """Canonicalise, drop unusable URLs and remove duplicates, keeping first-seen order."""
    seen: dict[str, None] = {}
    for url in urls:
        try:
            seen.setdefault(canonical_url(url))
        except ValueError:
            continue
    return list(seen)
