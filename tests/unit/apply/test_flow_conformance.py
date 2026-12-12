"""FR-25, NFR-3, AC-25 (A14): the hand-written ApplyFlow passes the conformance suite."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from flow_conformance import FlowConformance
from sqlalchemy import Engine, create_engine

from atalanta.apply.audit import AuditLog
from atalanta.apply.flow.handwritten import HandWrittenFlow
from atalanta.apply.flow.protocol import ApplyFlow
from atalanta.apply.store.migrate import upgrade_apply_store

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{(tmp_path / 'apply.db').as_posix()}")
    upgrade_apply_store(engine, snapshot_dir=tmp_path / "snap")
    return engine


class TestHandwrittenFlow(FlowConformance):
    """The `[handwritten]` conformance run."""

    @staticmethod
    def make_flow(engine: Engine, audit: AuditLog) -> ApplyFlow:
        return HandWrittenFlow(engine, audit, clock=lambda: NOW)
