"""Host allowlist, security headers and the CSRF dependency (FR-31, T-36).

The Host check is the DNS-rebinding defence: a page on an attacker's name that resolves to
127.0.0.1 still sends the attacker's name in `Host`, so it gets 400. Security headers wrap
every response, including those refusals.
"""

from __future__ import annotations

from collections.abc import Iterable, MutableMapping
from typing import Any, Final
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from odyssean.config.settings import LOOPBACK_HOSTS

CSP: Final = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; "
    "frame-ancestors 'none'; object-src 'none'"
)
SECURITY_HEADERS: Final = {
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    # not no-referrer: Chromium then sends `Origin: null` on form POSTs, which CSRF refuses
    "referrer-policy": "same-origin",
    "cache-control": "no-store",  # profile pages hold CV data
    "cross-origin-resource-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
}
SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER: Final = "x-csrf-token"
CSRF_FIELD: Final = "csrf_token"
_UNBOUND_ADDRESSES: Final = frozenset({"0.0.0.0", "::"})  # noqa: S104


def parse_host(value: str) -> tuple[str, int | None] | None:
    """Split a Host header into (hostname, port); None when it is malformed."""
    try:
        parts = urlsplit(f"//{value}")
        return (parts.hostname or "", parts.port) if parts.hostname else None
    except ValueError:
        return None


def allowed_hosts(bind_host: str, extra: Iterable[str] = ()) -> frozenset[str]:
    names = set(LOOPBACK_HOSTS) | {"localhost"} | set(extra)
    if bind_host not in _UNBOUND_ADDRESSES:
        names.add(bind_host)
    return frozenset(name.casefold() for name in names)


def host_permitted(value: str | None, hosts: frozenset[str], port: int) -> bool:
    parsed = parse_host(value) if value else None
    return parsed is not None and parsed[0].casefold() in hosts and parsed[1] == port


class HostGuard:
    """Answer 400 to any request whose Host header is not one of ours."""

    def __init__(self, app: ASGIApp, hosts: frozenset[str], port: int) -> None:
        self.app, self.hosts, self.port = app, hosts, port

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope["headers"])
            value = headers.get(b"host", b"").decode("latin-1")
            if not host_permitted(value, self.hosts, self.port):
                await _plain(scope, receive, send, 400, "Invalid Host header")
                return
        await self.app(scope, receive, send)


async def _plain(scope: Scope, receive: Receive, send: Send, status: int, body: str) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    payload = body.encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(payload)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class SecurityHeaders:
    """Add the fixed security headers to every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers += [
                    (k.encode(), v.encode())
                    for k, v in SECURITY_HEADERS.items()
                    if k.encode() not in present
                ]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, wrapped)


async def csrf_protect(request: Request) -> None:
    """App-wide dependency: unsafe methods need a valid token and a same-origin Origin."""
    if request.method in SAFE_METHODS:
        return
    state: MutableMapping[str, Any] = request.app.state._state
    origin = request.headers.get("origin")
    if origin and origin != "null":
        if not host_permitted(urlsplit(origin).netloc, state["hosts"], state["port"]):
            raise HTTPException(status_code=403, detail="Cross-origin request refused")
    elif origin == "null":
        raise HTTPException(status_code=403, detail="Cross-origin request refused")
    token = request.headers.get(CSRF_HEADER)
    if token is None and _is_form(request):
        token = str((await request.form()).get(CSRF_FIELD) or "")
    if not state["csrf"].verify(token):
        raise HTTPException(status_code=403, detail="Missing or invalid CSRF token")


def _is_form(request: Request) -> bool:
    kind = request.headers.get("content-type", "")
    return kind.startswith(("application/x-www-form-urlencoded", "multipart/form-data"))
