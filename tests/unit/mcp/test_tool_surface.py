"""SPEC-005 FR-47 (L81): the listed tools are three, read-only, with no URL or write argument."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine

pytest.importorskip("mcp")


async def test_three_read_only_tools_no_url_argument() -> None:
    """FR-47: names are fixed, each is annotated read-only, no schema accepts a URI."""
    from odyssean.mcp.server import build_server

    server = build_server(create_engine("sqlite://"))
    listed = await server.list_tools()
    assert sorted(t.name for t in listed) == ["market_stats", "search_jobs", "source_status"]
    for tool in listed:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False
        assert len(tool.description or "") <= 160
        assert '"format": "uri"' not in str(tool.input_schema).replace("'", '"')
