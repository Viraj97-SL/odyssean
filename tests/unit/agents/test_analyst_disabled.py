"""FR-50, AC-52: with NullLLM the analyst returns a typed `agent_disabled` and makes no call."""

from pathlib import Path

from sqlalchemy import Engine

from analyst_helpers import WEEK, sample_cells
from odyssean.agents.analyst.run import run_analyst
from odyssean.agents.analyst.source import MetricCell, StaticMetricSource
from odyssean.agents.proposals import ProposalStore
from odyssean.config.settings import Settings
from odyssean.llm.null import NullLLM
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store


def _engine(tmp_path: Path) -> Engine:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return engine


class _CountingSource(StaticMetricSource):
    def __init__(self, cells: list[MetricCell]) -> None:
        super().__init__(cells)
        self.reads = 0

    def cells(self, week: str) -> list[MetricCell]:
        self.reads += 1
        return super().cells(week)


async def test_nullllm_typed_outcome(tmp_path: Path) -> None:
    """FR-50: NullLLM gives agent_disabled, not a silent success, with no file and no proposal."""
    store = ProposalStore(_engine(tmp_path))
    source = _CountingSource(sample_cells())
    outcome = await run_analyst(NullLLM(), source, store, week=WEEK, data_dir=tmp_path / "data")
    assert outcome.status == "agent_disabled"
    assert outcome.draft_file is None
    assert outcome.proposal_id is None
    assert store.list_proposals() == []
    assert not (tmp_path / "data" / "agents").exists()
    assert source.reads == 0  # not even the figures were read
