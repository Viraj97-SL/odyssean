"""SPEC-005 FR-47, FR-48 (AC-48, AC-49): the stdio server as a subprocess, via the SDK client."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp_support import SERVER_ARGS, server_env, synthetic_engine


async def test_stdio_server_lists_and_calls_each_tool(tmp_path: Path) -> None:
    """Start `odyssean mcp serve`, list the tools, call each, and see a refused argument."""
    synthetic_engine(
        tmp_path,
        [{"job_id": "e1", "description": "Train ranking models. Email me at a@b.example."}],
    ).dispose()
    params = StdioServerParameters(
        command=sys.executable, args=SERVER_ARGS, env=server_env(tmp_path)
    )
    async with Client(params) as client:
        listed = await client.list_tools()
        assert sorted(t.name for t in listed.tools) == [
            "market_stats",
            "search_jobs",
            "source_status",
        ]
        found = await client.call_tool("search_jobs", {"args": {"query": "ranking"}})
        assert not found.is_error
        assert found.structured_content is not None
        assert found.structured_content["jobs"][0]["job_id"] == "e1"
        assert "a@b.example" not in str(found.structured_content)
        stats = await client.call_tool("market_stats", {"args": {}})
        assert not stats.is_error
        assert stats.structured_content is not None
        assert stats.structured_content["cells"] == []
        status = await client.call_tool("source_status", {})
        assert not status.is_error
        refused = await client.call_tool("search_jobs", {"args": {"limit": 999}})
        assert refused.is_error
