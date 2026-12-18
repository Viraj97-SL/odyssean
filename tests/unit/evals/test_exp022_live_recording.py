"""FR-13, FR-14, FR-15: EXP-022 `--live` records every arm, reports spend and run settings."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_stubs import ScriptedLLM, final_reply
from odyssean.cli import app, eval_run_runtime
from odyssean.evals.experiments import runtime_run
from odyssean.llm.protocol import LLMProviderError, LLMResponse
from runtime_exp_helpers import FAKE_FOOTPRINT, git_repo_with_exp022

pytest.importorskip("pydantic_ai")

COST = 0.001


class _QuotaLLM:
    name = "quota"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        raise LLMProviderError("quota exceeded sk-secret", status_code=429)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_repo_with_exp022(tmp_path / "repo")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)
    monkeypatch.setenv("ODYSSEAN_LLM_INPUT_USD_PER_MTOK", "1.5")
    monkeypatch.setenv("ODYSSEAN_LLM_OUTPUT_USD_PER_MTOK", "7.5")
    monkeypatch.setenv("ODYSSEAN_LLM_MAX_CALLS_PER_RUN", "1000")
    monkeypatch.setenv("ODYSSEAN_LLM_MAX_COST_USD_PER_RUN", "50")
    monkeypatch.setenv("ODYSSEAN_LLM_THINKING_LEVEL", "low")
    monkeypatch.setattr(runtime_run, "measure_footprint", lambda arm, lock, **_: FAKE_FOOTPRINT)
    return tmp_path


def _invoke(workspace: Path, arm: str, *extra: str) -> tuple[int, str]:
    args = [
        "eval", "run", "EXP-022", "--repo", str(workspace / "repo"),
        "--evals-root", str(workspace / "repo" / "docs" / "evals"),
        "--recordings", str(workspace / "rec"), "--arm", arm, *extra,
    ]  # fmt: skip
    result = CliRunner().invoke(app, args)
    return result.exit_code, result.output


def _frozen(workspace: Path, arm: str) -> dict[str, object]:
    path = workspace / "repo" / "docs" / "evals" / "agents" / "results" / f"EXP-022-{arm}.json"
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _provider(monkeypatch: pytest.MonkeyPatch) -> ScriptedLLM:
    fake = ScriptedLLM([final_reply(roles=3)], cost=COST)
    monkeypatch.setattr(eval_run_runtime, "build_provider_client", lambda settings: fake)
    return fake


@pytest.mark.parametrize("arm", ["hand-written", "pydantic-ai"])
def test_live_records_each_arm_and_replay_reproduces_the_metrics(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, arm: str
) -> None:
    """Root cause check: a fake provider in record mode writes recordings for the arm."""
    fake = _provider(monkeypatch)
    code, out = _invoke(workspace, arm, "--live", "--approve-usd", "5")
    assert code == 0, out
    assert list((workspace / "rec").glob("*.json")), "the arm wrote no recordings"
    live = _frozen(workspace, arm)
    monkeypatch.setattr(
        eval_run_runtime, "build_provider_client", lambda s: pytest.fail("replay must not call")
    )
    code, out = _invoke(workspace, arm)
    assert code == 0, out
    replay = _frozen(workspace, arm)
    assert replay["metrics"] == live["metrics"]
    assert len(fake.prompts) > 0


def test_spend_settings_and_notes_are_reported(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _provider(monkeypatch)
    code, out = _invoke(workspace, "hand-written", "--live", "--approve-usd", "5")
    assert code == 0, out
    frozen = _frozen(workspace, "hand-written")
    spend = frozen["spend"]
    assert isinstance(spend, dict)
    assert spend["llm_calls"] == len(fake.prompts)
    assert spend["cost_usd"] == pytest.approx(len(fake.prompts) * COST)
    assert spend["input_tokens"] == 10 * len(fake.prompts)
    assert "spent in this run" in spend["basis"]
    assert "used" in str(frozen["recordings_note"])
    keys = frozen["recording_keys"]
    assert isinstance(keys, dict)
    assert keys["count"] == len(list((workspace / "rec").glob("*.json")))
    assert len(str(keys["sha256"])) == 64
    assert frozen["manifest"]["run_settings"] == {  # type: ignore[index]
        "mode": "record", "thinking_level": "low", "thinking_budget": None,
        "max_output_tokens": 1024,
    }  # fmt: skip
    assert "Spend:" in out
    assert "Recordings: hand-written used" in out

    code, out = _invoke(workspace, "hand-written")
    assert code == 0, out
    replayed = _frozen(workspace, "hand-written")
    assert replayed["manifest"]["run_settings"]["mode"] == "replay"  # type: ignore[index]
    assert replayed["spend"]["cost_usd"] == spend["cost_usd"]  # type: ignore[index]
    assert "recorded cost of the recordings used" in replayed["spend"]["basis"]  # type: ignore[index]


def test_a_failed_live_call_refuses_instead_of_scoring_a_failed_trial(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(eval_run_runtime, "build_provider_client", lambda s: _QuotaLLM())
    code, out = _invoke(workspace, "pydantic-ai", "--live", "--approve-usd", "5")
    assert code == 3
    assert "status=429" in out
    assert "quota or rate limit" in out
    assert "sk-secret" not in out
    assert not (workspace / "repo" / "docs" / "evals" / "agents" / "results").exists()
