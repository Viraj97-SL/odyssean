"""HTTP for the apply package: the shared client over a read-only transport (FR-5, A09, A26).

Every client the apply package builds goes through here, so a POST, PUT, credential header or
submit-endpoint URL raises `SubmitApiForbidden` before a byte leaves the machine.
"""

from __future__ import annotations

import httpx

from odyssean.apply.readonly import AsyncReadOnlyTransport
from odyssean.connectors.http.client import HttpClient


def make_apply_http_client(inner: httpx.AsyncBaseTransport | None = None) -> HttpClient:
    """A shared `HttpClient` whose transport is wrapped in the read-only guard."""
    return HttpClient(transport=AsyncReadOnlyTransport(inner or httpx.AsyncHTTPTransport()))
