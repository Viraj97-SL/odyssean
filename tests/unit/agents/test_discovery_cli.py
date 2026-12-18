"""FR-37, FR-38, FR-49: `agent discover run` leaves proposals only and feeds `agent approve`."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_stubs import ScriptedLLM, final_reply, tool_reply
from discovery_helpers import LONDON, NOW, FakeAts, default_registry, greenhouse_payload
from odyssean.agents.discovery_verify import SourcesCheckVerifier
from odyssean.agents.proposals import ProposalStore
from odyssean.cli import agent_discover, app
from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL
from odyssean.config.settings import Settings
from odyssean.llm.null import NullLLM
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

BOARDS = {"larkspur": greenhouse_payload([LONDON, LONDON], company_name="Larkspur AI")}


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


def _price(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_LLM_INPUT_USD_PER_MTOK", "1.5")
    monkeypatch.setenv("ODYSSEAN_LLM_OUTPUT_USD_PER_MTOK", "7.5")


def _scripted(monkeypatch: pytest.MonkeyPatch) -> ScriptedLLM:
    args = {"ats_vendor": "greenhouse", "board_slug": "larkspur"}
    llm = ScriptedLLM(
        [
            tool_reply("verify_board", **args),
            tool_reply("propose_employer", name="Larkspur AI", **args),
            final_reply(proposed=1),
        ]
    )
    monkeypatch.setattr(agent_discover, "_build_llm", lambda settings: llm)
    return llm


def _agent_args(seeds: Path, recordings: Path, *extra: str) -> list[str]:
    return [
        "agent", "discover", "run", "--candidates", str(seeds), "--recordings", str(recordings),
        *extra,
    ]  # fmt: skip


def test_agent_run_with_live_and_approval_records_and_proposes_only(
    rig: tuple[CliRunner, Path, FakeAts],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-14, FR-38, FR-39: an approved live run prints the estimate, records, proposes only."""
    runner, seeds, _ = rig
    _price(monkeypatch)
    _scripted(monkeypatch)
    rec = tmp_path / "rec"
    done = runner.invoke(app, _agent_args(seeds, rec, "--live", "--approve-usd", "1.0"))
    assert done.exit_code == 0, done.output
    assert done.output.lstrip().startswith("estimate:")
    assert list(rec.glob("*.json")), "live answers are recorded"
    store = _store(tmp_path)
    assert [p.kind for p in store.list_proposals(status="pending")] == ["employer"]
    assert store.list_proposals()[0].run_id.startswith("discover-")


def test_recorded_run_replays_offline_without_live(
    rig: tuple[CliRunner, Path, FakeAts],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-13, FR-14: `--recordings` alone replays and builds no provider client."""
    runner, seeds, _ = rig
    _price(monkeypatch)
    _scripted(monkeypatch)
    rec = tmp_path / "rec"
    live = runner.invoke(app, _agent_args(seeds, rec, "--live", "--approve-usd", "1.0"))
    assert live.exit_code == 0, live.output

    def explode(settings: object) -> object:
        raise AssertionError("replay must not build a provider client")

    monkeypatch.setattr(agent_discover, "_build_llm", explode)
    replayed = runner.invoke(app, _agent_args(seeds, rec))
    assert replayed.exit_code == 0, replayed.output
    assert "estimate:" not in replayed.output


def test_agent_run_refuses_without_live_or_recordings(
    rig: tuple[CliRunner, Path, FakeAts], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-14, T-65: no flag, no spend: the agent arm refuses before any provider is built."""
    runner, seeds, fake = rig
    _price(monkeypatch)

    def explode(settings: object) -> object:
        raise AssertionError("no provider client may be built")

    monkeypatch.setattr(agent_discover, "_build_llm", explode)
    refused = runner.invoke(app, ["agent", "discover", "run", "--candidates", str(seeds)])
    assert refused.exit_code == EXIT_POLICY_REFUSAL
    assert "--live" in refused.output
    assert "--baseline" in refused.output
    assert not fake.requests


def test_live_refuses_when_approval_is_below_the_estimate(
    rig: tuple[CliRunner, Path, FakeAts], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-14: the estimate is printed, then a low or missing approval refuses before any call."""
    runner, seeds, _ = rig
    _price(monkeypatch)
    llm = _scripted(monkeypatch)
    for extra in (["--approve-usd", "0.0000001"], []):
        refused = runner.invoke(app, _agent_args(seeds, tmp_path / "rec", "--live", *extra))
        assert refused.exit_code == EXIT_POLICY_REFUSAL, refused.output
        assert "estimate:" in refused.output
        assert "--approve-usd" in refused.output
    assert llm.prompts == []


def test_live_refuses_when_prices_are_unset(
    rig: tuple[CliRunner, Path, FakeAts], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-14: a zero price means no estimate and no cap mean anything, so refuse."""
    runner, seeds, _ = rig
    monkeypatch.delenv("ODYSSEAN_LLM_INPUT_USD_PER_MTOK", raising=False)
    monkeypatch.delenv("ODYSSEAN_LLM_OUTPUT_USD_PER_MTOK", raising=False)
    llm = _scripted(monkeypatch)
    refused = runner.invoke(
        app, _agent_args(seeds, tmp_path / "rec", "--live", "--approve-usd", "5")
    )
    assert refused.exit_code == EXIT_POLICY_REFUSAL, refused.output
    assert "llm.input_usd_per_mtok" in refused.output
    assert llm.prompts == []


def test_live_run_is_capped_by_max_calls_per_run(
    rig: tuple[CliRunner, Path, FakeAts], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-14, FR-34: the config call cap bounds the estimate and the budget of the run."""
    runner, seeds, _ = rig
    _price(monkeypatch)
    monkeypatch.setenv("ODYSSEAN_LLM_MAX_CALLS_PER_RUN", "1")
    llm = _scripted(monkeypatch)
    runner.invoke(app, _agent_args(seeds, tmp_path / "rec", "--live", "--approve-usd", "1.0"))
    assert len(llm.prompts) <= 1


def test_baseline_needs_no_flag_and_no_model(
    rig: tuple[CliRunner, Path, FakeAts], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-38: `--baseline` is unaffected by the live guard and builds no model client."""
    runner, seeds, _ = rig

    def explode(settings: object) -> object:
        raise AssertionError("the baseline must not build a model client")

    monkeypatch.setattr(agent_discover, "_build_llm", explode)
    args = ["agent", "discover", "run", "--baseline", "--candidates", str(seeds)]
    done = runner.invoke(app, args)
    assert done.exit_code == 0, done.output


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
