"""FR-14, FR-15, FR-20, FR-33: `odyssean eval run EXP-022` replays, stores, freezes and guards."""

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import Settings
from odyssean.evals.experiments import runtime_run
from odyssean.evals.experiments.runtime_run import trial_seeds
from odyssean.evals.records import load_records
from odyssean.evals.results_page import render_results_page
from odyssean.evals.retrieval_stats import DEFAULT_SEED
from odyssean.storage.eval_store import ensure_eval_store
from runtime_exp_helpers import FAKE_FOOTPRINT, git_repo_with_exp022, record_all


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_repo_with_exp022(tmp_path / "repo")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)
    monkeypatch.setattr(runtime_run, "measure_footprint", lambda arm, lock, **_: FAKE_FOOTPRINT)
    return tmp_path


def _invoke(workspace: Path, *extra: str) -> tuple[int, str]:
    args = [
        "eval", "run", "EXP-022", "--repo", str(workspace / "repo"),
        "--evals-root", str(workspace / "repo" / "docs" / "evals"),
        "--recordings", str(workspace / "rec"), *extra,
    ]  # fmt: skip
    result = CliRunner().invoke(app, args)
    return result.exit_code, result.output


def _price(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_LLM_INPUT_USD_PER_MTOK", "1.5")
    monkeypatch.setenv("ODYSSEAN_LLM_OUTPUT_USD_PER_MTOK", "7.5")


def test_replay_stores_the_record_freezes_the_results_and_reports(workspace: Path) -> None:
    """FR-15, FR-59: replay needs no pairs; the record, the file and the report all appear."""
    record_all(workspace / "rec", trial_seeds(DEFAULT_SEED))
    code, out = _invoke(workspace, "--arm", "hand-written")
    assert code == 0, out
    assert "| pass_pow_3 | 1 | not run |" in out
    assert "default stays `hand-written`" in out
    results = (
        workspace / "repo" / "docs" / "evals" / "agents" / "results" / "EXP-022-hand-written.json"
    )
    frozen = json.loads(results.read_text(encoding="utf-8"))
    assert frozen["manifest"]["command"].startswith("odyssean eval run EXP-022 --arm hand-written")
    assert frozen["manifest"]["decision_rule_hash"]
    assert frozen["metrics"]["pass_pow_3"] == 1.0
    assert sorted(frozen["manifest"]["seeds"]) == [f"trial_{i}" for i in range(1, 6)]
    assert len(frozen["manifest"]["data_hashes"]) == 5
    assert frozen["langgraph_trigger_scenario"] is None
    settings = Settings(_env_file=None, data_dir=workspace / "data")
    engine = ensure_eval_store(settings)
    assert [r.manifest.arm for r in load_records(engine, "EXP-022")] == ["hand-written"]
    engine.dispose()
    page = render_results_page(
        workspace / "repo" / "docs" / "evals", workspace / "repo" / "docs" / "experiments"
    )
    assert "EXP-022-hand-written.json" in page
    assert "RULE CHANGED" not in page


def test_a_missing_recording_refuses_with_exit_3(workspace: Path) -> None:
    """FR-13: replay with no recordings refuses; nothing is stored or frozen."""
    code, out = _invoke(workspace, "--arm", "hand-written")
    assert code == 3
    assert "missing recording" in out
    assert not (workspace / "repo" / "docs" / "evals" / "agents" / "results").exists()


def test_live_without_approval_prints_the_estimate_first_then_refuses(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-14, AC-14: the estimate is the first line; low or missing approval refuses."""
    _price(monkeypatch)
    for extra in ([], ["--approve-usd", "0.0001"]):
        code, out = _invoke(workspace, "--arm", "hand-written", "--live", *extra)
        assert code == 3, out
        assert out.splitlines()[0].startswith("estimate: 200 calls, ")
        assert "--approve-usd" in out
    assert not (workspace / "rec").exists()


def test_live_refuses_when_the_price_is_unset(workspace: Path) -> None:
    """FR-14: no price, no estimate, no run."""
    code, out = _invoke(workspace, "--arm", "hand-written", "--live", "--approve-usd", "50")
    assert code == 3
    assert "llm.input_usd_per_mtok" in out


def test_live_refuses_when_the_run_caps_are_below_the_estimate(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-14, T-65: an approved estimate above llm.max_calls_per_run still refuses up front."""
    _price(monkeypatch)
    code, out = _invoke(workspace, "--arm", "hand-written", "--live", "--approve-usd", "50")
    assert code == 3
    assert "max_calls_per_run" in out
    assert not (workspace / "rec").exists()


def test_pydantic_ai_arm_refuses_when_the_extra_is_missing(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-32: without the extra the framework arm refuses with the install hint."""
    monkeypatch.setitem(sys.modules, "odyssean.agents.pydanticai_runtime", None)
    code, out = _invoke(workspace, "--arm", "pydantic-ai")
    assert code == 3
    assert "agents-pydanticai" in out


def test_unknown_arm_and_pairs_still_required_for_other_experiments(workspace: Path) -> None:
    """FR-15: EXP-022 alone drops --pairs; every other experiment still needs it."""
    code, out = _invoke(workspace, "--arm", "nope")
    assert code == 1
    assert "unknown arm" in out
    result = CliRunner().invoke(app, ["eval", "run", "EXP-019"])
    assert result.exit_code != 0
    assert "--pairs is required" in result.output
