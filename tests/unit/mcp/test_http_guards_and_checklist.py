"""SPEC-005 FR-48 (L82, AC-49, AC-50): loopback HTTP guards and the OWASP checklist."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import create_engine
from typer.testing import CliRunner

from odyssean.domain.errors import ConfigurationError
from odyssean.mcp import guards, schemas

if TYPE_CHECKING:
    from starlette.testclient import TestClient

pytest.importorskip("mcp")

PORT = 8765
REPO = Path(__file__).resolve().parents[3]
CHECKLIST = REPO / "docs" / "plans" / "notes" / "mcp-owasp-checklist.md"
ANSI = re.compile(r"\x1b\[[0-9;]*m")  # CI renders help with colour codes that split option names
BODY = '{"jsonrpc":"2.0","id":1,"method":"ping"}'


def _client(**kwargs: Any) -> TestClient:
    from starlette.testclient import TestClient

    from odyssean.mcp.server import build_http_app

    app = build_http_app(create_engine("sqlite://"), port=PORT)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}", **kwargs)


def test_bind_host_must_be_loopback() -> None:
    """AC-49: a non-loopback bind is refused."""
    for host in ("127.0.0.1", "localhost", "::1"):
        assert guards.validate_bind_host(host) == host
    for host in ("0.0.0.0", "192.168.1.5", "example.com", ""):  # noqa: S104
        with pytest.raises(ConfigurationError):
            guards.validate_bind_host(host)


def test_http_guards_and_checklist() -> None:
    """AC-49/AC-50: foreign Host, foreign Origin and oversize bodies are refused; checklist ok."""
    headers = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
    }
    with _client() as client:
        foreign_host = client.post(
            "/mcp", content=BODY, headers={**headers, "host": "evil.example"}
        )
        assert foreign_host.status_code == 421
        foreign_origin = client.post(
            "/mcp", content=BODY, headers={**headers, "origin": "http://evil.example"}
        )
        assert foreign_origin.status_code == 403
        allowed = client.post(
            "/mcp", content=BODY, headers={**headers, "origin": f"http://localhost:{PORT}"}
        )
        assert allowed.status_code not in (403, 421)
        too_big = client.post(
            "/mcp", content="x" * (schemas.MAX_REQUEST_BYTES + 1), headers=headers
        )
        assert too_big.status_code == 413
    _assert_checklist_complete()


def _assert_checklist_complete() -> None:
    text = CHECKLIST.read_text(encoding="utf-8")
    rows = [r for r in text.splitlines() if r.startswith("| ") and "---" not in r][1:]
    assert len(rows) >= 8
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        assert cells[2] in {"Done", "Partly done", "Not applicable"}, row
        refs = re.findall(r"tests/unit/mcp/(\w+\.py)::(\w+)", cells[3])
        assert refs, f"no test reference: {row}"
        for filename, name in refs:
            source = (REPO / "tests" / "unit" / "mcp" / filename).read_text(encoding="utf-8")
            assert f"def {name}(" in source, f"{filename}::{name} does not exist"


def test_http_flag_is_off_by_default_and_refuses_foreign_bind() -> None:
    """AC-49: `serve` defaults to stdio; `--http --host 0.0.0.0` exits non-zero before binding."""
    from odyssean.cli import app

    runner = CliRunner()
    helptext = ANSI.sub("", runner.invoke(app, ["mcp", "serve", "--help"]).output)
    assert "--http" in helptext
    assert (guards.DEFAULT_HTTP_HOST, guards.DEFAULT_HTTP_PORT) == ("127.0.0.1", 8765)
    result = runner.invoke(app, ["mcp", "serve", "--http", "--host", "0.0.0.0"])  # noqa: S104
    assert result.exit_code != 0
    assert "loopback" in result.output
