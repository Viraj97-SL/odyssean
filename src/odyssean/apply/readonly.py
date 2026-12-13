"""Read-only HTTP guard for assisted apply (FR-5; AC-5).

Assisted apply only ever GETs public job data. The user submits in the browser; the tool never
calls an ATS submit endpoint (Greenhouse job-board POST, Lever postings POST, Ashby
`applicationForm.submit`) and never holds employer API keys. Wrap any HTTP transport used by the
apply package in `ReadOnlyTransport` so a violation raises before a byte leaves the machine.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

import httpx

SAFE_METHODS: Final = frozenset({"GET", "HEAD"})
CREDENTIAL_HEADERS: Final = frozenset({"authorization", "proxy-authorization", "x-api-key"})
SUBMIT_MARKERS: Final = ("applicationform.submit", "apisubmitsingleapplicationform")


class SubmitApiForbidden(Exception):  # noqa: N818 - named for what it forbids
    """Raised on any non-read-only call, employer credential, or submit-endpoint reference."""


def check_request(method: str, url: str, headers: Mapping[str, str] | None = None) -> None:
    """Raise `SubmitApiForbidden` unless this is a credential-free GET or HEAD of non-submit URL."""
    if method.upper() not in SAFE_METHODS:
        raise SubmitApiForbidden(f"{method.upper()} is not allowed; assisted apply is read-only")
    lowered = url.lower()
    if any(marker in lowered for marker in SUBMIT_MARKERS):
        raise SubmitApiForbidden("ATS submit endpoint refused")
    if any(name.lower() in CREDENTIAL_HEADERS for name in (headers or {})):
        raise SubmitApiForbidden("credential headers are never sent (no employer API keys)")


def _check(request: httpx.Request) -> None:
    check_request(request.method, str(request.url), dict(request.headers))


class ReadOnlyTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        _check(request)
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


class AsyncReadOnlyTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        _check(request)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
