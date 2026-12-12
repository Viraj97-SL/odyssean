"""Pipeline stage wrapper for de-duplication (FR-17 to FR-20)."""

from __future__ import annotations

from sqlalchemy import Connection

from atalanta.config.settings import DedupSettings
from atalanta.dedup.audit import run_dedup
from atalanta.pipeline.stage import StageContext


class DedupStage:
    """Recompute clusters and the merge audit trail after the clean layer changed."""

    name = "dedup"

    def __init__(self, params: DedupSettings) -> None:
        self._params = params

    def run(self, conn: Connection, ctx: StageContext) -> dict[str, int]:
        result = run_dedup(conn, self._params)
        return {"jobs": result.jobs, "merged": result.merged}
