"""FR-37, FR-38, FR-49: `agent discover run` leaves proposals only and feeds `agent approve`."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_stubs import ScriptedLLM, final_reply, tool_reply
from discovery_helpers import LONDON, NOW, FakeAts, default_registry, greenhouse_payload
from odyssean.agents.discovery_verify import SourcesCheckVerifier
from odyssean.agents.proposals import ProposalStore
from odyssean.cli import agent_discover, app
from odyssean.config.settings import Settings
from odyssean.llm.null import NullLLM
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

BOARDS = {"larkspur": greenhouse_payload([LONDON, LONDON])}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[CliRunner, Path, FakeAts]:
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    fake = FakeAts(BOARDS)
    monkeypatch.setattr(
        agent_discover,
        "_build_verifier",
        lambda settings: SourcesCheckVerifier(default_registry(), fake.http(), now=lambda: NOW),
    )
    seeds = tmp_path / "seeds.csv"
    seeds.write_text(
        "name,ats_vendor,board_slug\nLarkspur AI,,\nGhost Robotics,,\n", encoding="utf-8"
    )
    return CliRunner(), seeds, fake


def _store(tmp_path: Path) -> ProposalStore:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return ProposalStore(engine)


def test_baseline_run_leaves_a_pending_proposal_that_approve_exports(
    rig: tuple[CliRunner, Path, FakeAts], tmp_path: Path
) -> None:
    """FR-37, FR-49: the baseline proposes; `agent approve` writes the importable CSV."""
    runner, seeds, _ = rig
    done = runner.invoke(
        app, ["agent", "discover", "run", "--baseline", "--candidates", str(seeds)]
    )
    assert done.exit_code == 0, done.output
    assert "1 proposal(s)" in done.output
    pending = _store(tmp_path).list_proposals(status="pending")
    assert [str(p.payload["name"]) for p in pending] == ["Larkspur AI"]
    out = tmp_path / "approved.csv"
    approved = runner.invoke(app, ["agent", "approve", pending[0].proposal_id, "--out", str(out)])
    assert approved.exit_code == 0, approved.output
    assert out.read_text(encoding="utf-8").splitlines()[1].startswith("Larkspur AI,greenhouse")


def test_agent_run_uses_the_configured_model_and_proposes_only(
    rig: tuple[CliRunner, Path, FakeAts],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-38, FR-39: the agent verifies, then proposes; the run row is recorded."""
    runner, seeds, _ = rig
    args = {"ats_vendor": "greenhouse", "board_slug": "larkspur"}
    llm = ScriptedLLM(
        [
            tool_reply("verify_board", **args),
            tool_reply("propose_employer", name="Larkspur AI", **args),
            final_reply(proposed=1),
        ]
    )
    monkeypatch.setattr(agent_discover, "_build_llm", lambda settings: llm)
    done = runner.invoke(app, ["agent", "discover", "run", "--candidates", str(seeds)])
    assert done.exit_code == 0, done.output
    store = _store(tmp_path)
    assert [p.kind for p in store.list_proposals(status="pending")] == ["employer"]
    assert store.list_proposals()[0].run_id.startswith("discover-")


def test_agent_run_without_a_model_is_refused_and_careers_flag_is_baseline_incompatible(
    rig: tuple[CliRunner, Path, FakeAts], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-34: no provider means no agent run; the careers flag does not apply to the baseline."""
    runner, seeds, fake = rig
    monkeypatch.setattr(agent_discover, "_build_llm", lambda settings: NullLLM())
    refused = runner.invoke(app, ["agent", "discover", "run", "--candidates", str(seeds)])
    assert refused.exit_code != 0
    assert "--baseline" in refused.output
    both = runner.invoke(app, ["agent", "discover", "run", "--baseline", "--allow-careers-fetch"])
    assert both.exit_code != 0
    assert not fake.requests
