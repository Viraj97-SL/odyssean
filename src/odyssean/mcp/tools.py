"""Tool bodies of the read-only MCP server. L80 skeleton: the bodies arrive with L81."""

from __future__ import annotations

from sqlalchemy import Connection

from odyssean.mcp.schemas import (
    MarketStatsArgs,
    MarketStatsResult,
    SearchJobsArgs,
    SearchJobsResult,
    SourceStatusResult,
)


class ToolNotReadyError(RuntimeError):
    """The tool body is not implemented yet."""


def search_jobs(conn: Connection, args: SearchJobsArgs) -> SearchJobsResult:
    raise ToolNotReadyError("search_jobs")


def market_stats(conn: Connection, args: MarketStatsArgs) -> MarketStatsResult:
    raise ToolNotReadyError("market_stats")


def source_status(conn: Connection) -> SourceStatusResult:
    raise ToolNotReadyError("source_status")
