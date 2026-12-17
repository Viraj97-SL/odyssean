"""Helpers shared by the UI page tests (the app fixtures live in tests/unit/ui/conftest.py)."""

import re
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

TOKEN_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def csrf_token(client: TestClient, path: str = "/cv") -> str:
    """The token a page embeds in its forms."""
    match = TOKEN_RE.search(client.get(path).text)
    assert match, f"no CSRF token on {path}"
    return match.group(1)


def upload(client: TestClient, pdf: Path, **fields: str) -> Any:
    # Any: TestClient answers with httpx2.Response or httpx.Response depending on what is installed.
    token = csrf_token(client)
    return client.post(
        "/cv",
        data={"csrf_token": token, **fields},
        files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")},
        follow_redirects=False,
    )
