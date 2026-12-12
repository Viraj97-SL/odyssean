"""FR-25, NFR-3, AC-25 (A14): the hand-written ApplyFlow passes the conformance suite."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from flow_conformance import FlowConformance
from sqlalchemy import Engine

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> Engine:
    return open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))


class TestHandwrittenFlow(FlowConformance):
    """The `[handwritten]` conformance run."""

    @staticmethod
    def make_flow(engine: Engine, audit: AuditLog) -> ApplyFlow:
        return HandWrittenFlow(engine, audit, clock=lambda: NOW)
