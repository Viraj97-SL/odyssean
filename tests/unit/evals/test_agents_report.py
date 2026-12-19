"""EXP-023 report: the side-by-side table and the pending proposals it writes."""

from __future__ import annotations

from pathlib import Path

from odyssean.agents.discovery_baseline import AcceptedBoard
from odyssean.agents.proposals import EMPLOYER_KIND, ProposalStore
from odyssean.config.settings import Settings
from odyssean.evals.experiments.agents_discovery_metrics import Verdict
from odyssean.evals.experiments.agents_report import render_table, write_proposals
from odyssean.evals.experiments.agents_runs import AGENT, BASELINE, DiscoveryRun
from odyssean.evals.experiments.agents_scenarios import DiscoveryScenario, Kind
from odyssean.evals.records import ArmOutcome, MetricValue
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store


def _store(tmp_path: Path) -> ProposalStore:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return ProposalStore(engine)


def _outcome(*metrics: MetricValue) -> ArmOutcome:
    return ArmOutcome(status="ok", metrics=list(metrics))


def _scenario(scenario_id: str, kind: Kind) -> DiscoveryScenario:
    return DiscoveryScenario(scenario_id=scenario_id, kind=kind, known=(), candidates=(), truth={})


def _run(arm: str, scenario_id: str, *boards: AcceptedBoard) -> DiscoveryRun:
    return DiscoveryRun(
        scenario_id=scenario_id,
        arm=arm,
        seed=None,
        accepted=boards,
        fetches=1,
        cost_usd=0.0,
        llm_calls=0,
        outcome="completed",
    )


def test_render_table_lists_every_headline_metric_with_intervals_and_the_verdict() -> None:
    baseline = _outcome(
        MetricValue(name="accept_rate", value=0.5, ci_low=0.25, ci_high=0.75, n=10),
        MetricValue(name="accept_rate.hide", value=0.4, n=5),  # not a headline metric
    )
    agent = _outcome(
        MetricValue(name="accept_rate", value=0.375, n=10),
        MetricValue(name="fetches_per_board", value=None, n=0),
    )
    verdict = Verdict(False, "baseline better", {"coverage": False, "precision": True})

    table = render_table("Agent A", baseline, agent, verdict)

    assert table.startswith("### Agent A")
    assert "| accept_rate | 0.500 [0.250, 0.750] | 0.375 |" in table
    assert "| fetches_per_board | n/a | n/a |" in table
    assert "accept_rate.hide" not in table
    assert "Verdict by the pre-registered rule: baseline better." in table
    assert "- coverage: fail" in table
    assert "- precision: pass" in table


def test_write_proposals_adds_each_new_board_once_as_pending(tmp_path: Path) -> None:
    store = _store(tmp_path)
    acme = AcceptedBoard(name="Acme", ats_vendor="greenhouse", board_slug="acme")
    zeta = AcceptedBoard(name="Zeta", ats_vendor="lever", board_slug="zeta")
    hidden = AcceptedBoard(name="Hidden", ats_vendor="ashby", board_slug="hidden")
    scenarios = [_scenario("new-1", "new"), _scenario("hide-1", "hide")]
    runs = {
        AGENT: [_run(AGENT, "new-1", acme), _run(AGENT, "hide-1", hidden)],
        BASELINE: [_run(BASELINE, "new-1", acme, zeta)],
    }

    counts = write_proposals(store, runs, scenarios)

    assert counts == {AGENT: 1, BASELINE: 1}  # acme once (agent first); hidden is not new
    stored = store.list_proposals()
    assert {p.payload["board_slug"] for p in stored} == {"acme", "zeta"}
    assert {p.kind for p in stored} == {EMPLOYER_KIND}
    assert {p.status for p in stored} == {"pending"}


def test_write_proposals_skips_boards_already_proposed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    acme = AcceptedBoard(name="Acme", ats_vendor="greenhouse", board_slug="acme")
    scenarios = [_scenario("new-1", "new")]
    runs = {AGENT: [_run(AGENT, "new-1", acme)], BASELINE: []}
    write_proposals(store, runs, scenarios)

    again = write_proposals(store, runs, scenarios)

    assert again == {AGENT: 0, BASELINE: 0}
    assert len(store.list_proposals()) == 1
