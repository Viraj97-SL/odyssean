"""FR-14, FR-49: `odyssean eval run EXP-023` refuses instead of scoring when it cannot replay."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL, EXIT_USAGE

ROOT = Path(__file__).resolve().parents[3]
EVALS = ROOT / "docs" / "evals"


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)


def _run(*extra: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["eval", "run", "EXP-023", "--evals-root", str(EVALS), *extra])
    return result.exit_code, result.output


def test_replay_with_nothing_recorded_is_refused_not_scored(tmp_path: Path) -> None:
    """A missing recording is a refusal (exit 3), never a failed run in the table."""
    code, out = _run("--recordings", str(tmp_path / "empty"), "--only", "s1-2026-W49")
    # the analyst baseline needs no recording, the agent trial does: nothing is stored
    assert code == EXIT_POLICY_REFUSAL
    assert "missing recording" in out


def test_unknown_scenario_is_a_usage_error(tmp_path: Path) -> None:
    code, out = _run("--recordings", str(tmp_path), "--only", "no-such-scenario")
    assert code == EXIT_USAGE
    assert "no scenario matches" in out


def test_live_records_one_agent_at_a_time(tmp_path: Path) -> None:
    code, out = _run(
        "--recordings", str(tmp_path), "--live", "--only", "hide-1", "--only", "s1-2026-W49"
    )
    assert code == EXIT_USAGE
    assert "one agent at a time" in out


RECORDINGS = EVALS / "agents" / "exp023" / "recordings"


def _replay_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The provider and model the committed recordings were keyed with; no key, no network."""
    monkeypatch.setenv("ODYSSEAN_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("ODYSSEAN_LLM_MODEL", "gemini-3.8-flash")
    monkeypatch.delenv("ODYSSEAN_LLM_API_KEY", raising=False)


def test_partial_replay_prints_each_run_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _replay_env(monkeypatch)
    code, out = _run(
        "--recordings",
        str(RECORDINGS),
        "--only",
        "s1-2026-W49",
        "--trial",
        "1",
        "--repo",
        str(ROOT),
    )
    assert code == 0, out
    assert "spend this run: 0 live call(s)" in out
    assert "analyst s1-2026-W49" in out
    assert "nothing stored (partial run)" in out


def test_full_replay_prints_both_tables_and_leaves_pending_proposals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _replay_env(monkeypatch)
    code, out = _run("--recordings", str(RECORDINGS), "--repo", str(ROOT), "--propose")
    assert code == 0, out
    assert "### Agent A, employer discovery" in out
    assert "### Agent B, Westwatch analyst" in out
    assert "Verdict by the pre-registered rule" in out
    assert "pending employer proposals written to the local eval store" in out
    assert (tmp_path / "data" / "eval" / "eval_store.db").exists()


def test_live_discovery_needs_the_seeded_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _replay_env(monkeypatch)
    code, out = _run("--recordings", str(tmp_path), "--live", "--only", "new-1")
    assert code != 0
    assert "lacks the seed employers" in out
