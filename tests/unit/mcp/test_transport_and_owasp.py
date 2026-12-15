"""SPEC-005 FR-48 (L80): stdio default, stderr-only logs, argument caps, pinned tool list."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from mcp_support import SERVER_ARGS, server_env, synthetic_engine
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine

from odyssean.mcp import schemas

pytest.importorskip("mcp")

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "0"},
    },
}


def test_argument_schemas_cap_and_reject() -> None:
    """FR-48: over-limit, unknown, URL and control-character arguments are refused."""
    ok = schemas.SearchJobsArgs(limit=schemas.MAX_RESULTS)
    assert ok.limit == schemas.MAX_RESULTS
    bad: list[dict[str, object]] = [
        {"limit": schemas.MAX_RESULTS + 1},
        {"limit": 0},
        {"query": "x" * (schemas.MAX_QUERY_CHARS + 1)},
        {"query": "see https://evil.example/x"},
        {"location": "www.evil.example"},
        {"query": "a\x00b"},
        {"role_family": "wizard"},
        {"write": "DROP TABLE job"},
    ]
    for kwargs in bad:
        with pytest.raises(ValidationError):
            schemas.SearchJobsArgs(**kwargs)
    with pytest.raises(ValidationError):
        schemas.MarketStatsArgs(limit=schemas.MAX_STATS_ROWS + 1)
    with pytest.raises(ValidationError):
        schemas.MarketStatsArgs(week="2026-12-07")
    with pytest.raises(ValidationError):
        schemas.MarketStatsArgs(metric="a; DROP TABLE job")


async def test_tool_list_hash_matches_pin() -> None:
    """FR-47/FR-48, T-64: the tool names, descriptions and schemas match the pinned digest."""
    from odyssean.mcp.server import build_server, tool_list_digest

    engine = _scratch_engine()
    try:
        server = build_server(engine)
        tools = await server.list_tools()
    finally:
        engine.dispose()
    assert sorted(t.name for t in tools) == ["market_stats", "search_jobs", "source_status"]
    assert tool_list_digest(tools) == schemas.PINNED_TOOL_LIST_SHA256, (
        "the tool list changed: review the diff, then update PINNED_TOOL_LIST_SHA256"
    )


def _scratch_engine() -> Engine:
    """The hash does not depend on the database: a throwaway in-memory engine will do."""
    return create_engine("sqlite://")


def test_stdio_stdout_is_protocol_only_and_logs_go_to_stderr(tmp_path: Path) -> None:
    """FR-48: stdout carries only JSON-RPC messages; the startup log is on stderr."""
    synthetic_engine(tmp_path).dispose()
    proc = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [sys.executable, *SERVER_ARGS],
        input=json.dumps(INITIALIZE) + "\n",
        capture_output=True,
        text=True,
        env=server_env(tmp_path),
        timeout=60,
        check=False,
    )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert lines, f"no protocol output; stderr was: {proc.stderr[-500:]}"
    for line in lines:
        assert json.loads(line)["jsonrpc"] == "2.0"
    assert "odyssean mcp" in proc.stderr
    assert "odyssean mcp" not in proc.stdout
