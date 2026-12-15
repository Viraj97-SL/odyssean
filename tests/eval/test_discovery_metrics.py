"""FR-40, FR-49 (AC-40): hide a seeded 30% of a synthetic registry and rediscover it.

SYNTHETIC: the world, the boards and the scripted stub agent are invented. The figures printed by
`test_prints_the_synthetic_comparison` show how the harness scores two arms, not how any real
agent or board source performs.
"""

from pathlib import Path

import pytest
from discovery_world import (
    SEED,
    build_world,
    known_employers,
    seed_candidates,
    stub_agent_llm,
)
from sqlalchemy import Engine

from odyssean.agents.discovery_arms import ArmOutcome, run_agent_arm, run_baseline_arm
from odyssean.agents.discovery_metrics import (
    DiscoveryMetrics,
    StubVerifier,
    hide_split,
    score_arm,
)
from odyssean.agents.proposals import ProposalStore
from odyssean.config.settings import Settings
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store


def _store(tmp_path: Path) -> ProposalStore:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine: Engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return ProposalStore(engine)


def test_hide_split_is_seeded_thirty_percent() -> None:
    """FR-40: three of ten are hidden, deterministically, and never overlap the visible set."""
    visible, hidden = hide_split(known_employers(), seed=SEED)
    assert (len(visible), len(hidden)) == (7, 3)
    assert hide_split(known_employers(), seed=SEED) == (visible, hidden)
    assert not {e.name for e in visible} & {e.name for e in hidden}
    assert hide_split(known_employers(), seed=SEED + 1)[1] != hidden
    assert hide_split([], seed=1) == ([], [])


async def _both_arms(tmp_path: Path) -> tuple[DiscoveryMetrics, DiscoveryMetrics, ArmOutcome]:
    world = build_world()
    visible, hidden = hide_split(known_employers(), seed=SEED)
    candidates = seed_candidates(hidden)
    store = _store(tmp_path)
    base = await run_baseline_arm(
        verifier=StubVerifier(world),
        store=store,
        candidates=candidates,
        known=visible,
        run_id="run-base",
    )
    agent = await run_agent_arm(
        llm=stub_agent_llm(candidates, world),
        verifier=StubVerifier(world),
        store=store,
        candidates=candidates,
        known=visible,
        run_id="run-agent",
    )

    def score(arm: str, outcome: ArmOutcome) -> DiscoveryMetrics:
        return score_arm(
            arm,
            outcome.accepted,
            world=world,
            visible=visible,
            hidden=hidden,
            fetches=outcome.fetches,
            llm_cost_usd=outcome.llm_cost_usd,
        )

    return score("baseline", base), score("agent-stub", agent), agent


async def test_hide_and_rediscover_metrics(tmp_path: Path) -> None:
    """FR-40, AC-40: precision, recall, coverage added and cost per accepted, for both arms."""
    base, agent, outcome = await _both_arms(tmp_path)
    assert outcome.result is not None
    assert outcome.result.outcome == "completed"

    assert base.hidden == agent.hidden == 3
    for metrics in (base, agent):
        assert 0.0 <= metrics.rediscovery_recall <= 1.0
        assert metrics.coverage_added >= metrics.rediscovered
        assert metrics.fetches > 0
    # the baseline costs no model money; the stub agent does
    assert base.llm_cost_usd == 0.0
    assert base.cost_per_accepted_usd == 0.0
    assert agent.llm_cost_usd > 0.0
    assert agent.cost_per_accepted_usd == pytest.approx(
        agent.llm_cost_usd / agent.accepted, abs=1e-6
    )
    # the agent never proposes a decoy: every board it got accepted is the right company
    assert agent.precision == 1.0
    assert agent.accepted == agent.correct


async def test_prints_the_synthetic_comparison(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-49: both arms side by side on one synthetic set (labelled; for the report)."""
    base, agent, _ = await _both_arms(tmp_path)
    with capsys.disabled():
        for m in (base, agent):
            print(f"SYNTHETIC {m.model_dump_json()}")  # noqa: T201
    # the rule accepts a lookalike board for Marlow Robotics (a UK "marlow" board of another
    # company), and cannot guess Northwind's or Tarn's slug; the scripted agent is told them
    assert base.precision is not None
    assert base.precision < 1.0
    assert agent.rediscovery_recall > base.rediscovery_recall
    assert agent.fetches < base.fetches
