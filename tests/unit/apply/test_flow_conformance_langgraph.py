"""FR-25, AC-25 (A62): the LangGraph prototype passes the same conformance suite unchanged."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from flow_conformance import FlowConformance
from sqlalchemy import Engine

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> Engine:
    return open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))


class TestLangGraphFlow(FlowConformance):
    """The `[langgraph]` conformance run; skipped when the optional extra is absent."""

    @staticmethod
    def make_flow(engine: Engine, audit: AuditLog) -> ApplyFlow:
        pytest.importorskip("langgraph", reason="optional extra apply-langgraph not installed")
        from odyssean.apply.flow.langgraph_flow import LangGraphFlow

        return LangGraphFlow(engine, audit, clock=lambda: NOW)
