"""Small helpers shared by the first-party connectors: status and JSON checks with typed errors."""

from __future__ import annotations

import json
from typing import Any, Final
from urllib.parse import urlsplit

import httpx

from odyssean.connectors.http.client import SourceClient
from odyssean.domain.errors import ParseError, SourceUnavailable

HTTP_OK: Final = 200


async def get_ok(
    client: SourceClient, url: str, *, params: dict[str, str] | None = None
) -> httpx.Response:
    """GET and require HTTP 200; anything else is `SourceUnavailable` (host and status only)."""
    response = await client.get(url, params=params)
    if response.status_code != HTTP_OK:
        raise SourceUnavailable(
            f"HTTP {response.status_code} from {urlsplit(url).netloc}",
            source=client.source_id,
            status_code=response.status_code,
        )
    return response


def json_body(response: httpx.Response, *, source: str) -> Any:
    """The decoded JSON body, or `ParseError` when it is not JSON."""
    try:
        return json.loads(response.content)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ParseError("response is not valid JSON", source=source) from exc
