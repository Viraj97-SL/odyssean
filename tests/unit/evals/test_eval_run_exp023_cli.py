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
