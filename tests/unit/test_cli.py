"""FR-32 (AC-32), FR-38, FR-46: the CLI skeleton, exit codes, dry-run defaults, config show."""

import json
import os

import pytest
import typer
from typer.testing import CliRunner

from odyssean.cli import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, app
from odyssean.cli.stub import not_implemented

COMMANDS: list[list[str]] = [
    ["db", "init"],
    ["db", "migrate"],
    ["sources", "list"],
    ["sources", "enable"],
    ["sources", "disable"],
    ["sources", "check"],
    ["employers", "add"],
    ["employers", "import"],
    ["employers", "list"],
    ["ingest"],
    ["process"],
    ["run"],
    ["dedup", "explain"],
    ["snapshot", "build"],
    ["snapshot", "send"],
    ["metrics", "baseline"],
    ["metrics", "match"],
    ["metrics", "cv-parse"],
    ["metrics", "pii"],
    ["metrics", "fairness"],
    ["report", "last"],
    ["reference", "status"],
    ["config", "show"],
    ["cv", "add"],
    ["cv", "show"],
    ["cv", "edit"],
    ["cv", "delete"],
    ["cv", "redact-preview"],
    ["profile", "skills", "add"],
    ["profile", "skills", "remove"],
    ["profile", "skills", "list"],
    ["profile", "prefs", "set"],
    ["privacy", "status"],
    ["privacy", "preview"],
    ["privacy", "models", "fetch"],
    ["apply", "plan"],
    ["apply", "approve"],
    ["apply", "open"],
    ["apply", "status"],
    ["apply", "list"],
    ["apply", "outcome"],
    ["apply", "audit"],
    ["apply", "mark-submitted"],
    ["apply", "abandon"],
    ["apply", "doctor"],
    ["match", "dismiss"],
    ["match", "save"],
    ["match", "unmark"],
    ["ui"],
]

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: pytest.TempPathFactory) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(str(tmp_path))  # no stray .env is picked up
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")  # the cv/profile groups are gated


def test_help_root_lists_every_group() -> None:
    """AC-32: `odyssean --help` exits 0 and names every command group."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for group in {c[0] for c in COMMANDS}:
        assert group in result.output


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_help_all_commands(command: list[str]) -> None:
    """AC-32: every section 8.3 command has `--help` that exits 0 with help text."""
    result = runner.invoke(app, [*command, "--help"])
    assert result.exit_code == 0
    assert "Usage" in result.output


def test_send_defaults_to_dry_run() -> None:
    """AC-32: `snapshot send` with no flag sends nothing and says what it would send."""
    result = runner.invoke(app, ["snapshot", "send"])
    assert result.exit_code == 0
    assert "dry-run" in result.output.lower()
    assert "--confirm" in result.output


def test_send_confirm_without_a_built_snapshot_fails() -> None:
    """With --confirm and nothing built the command fails loudly (exit 1) rather than send."""
    result = runner.invoke(app, ["snapshot", "send", "--confirm"])
    assert result.exit_code == EXIT_HARD_FAILURE


def test_unimplemented_command_exits_one() -> None:
    """Skeleton commands fail with exit 1 and a message, never a silent success.

    Uses a throwaway app so the test does not depend on which real commands are
    still stubs (they are implemented one by one).
    """
    stub_app = typer.Typer()

    @stub_app.command()
    def pending() -> None:
        not_implemented("pending", "T00")

    result = runner.invoke(stub_app, [])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "not implemented" in result.output.lower()


def test_unknown_command_is_usage_error() -> None:
    """Exit code 2 for usage errors."""
    assert runner.invoke(app, ["no-such-command"]).exit_code == 2


def test_config_show_redacts_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-46: `config show` prints effective config with secrets as ***."""
    monkeypatch.setenv("ODYSSEAN_LLM_API_KEY", "s3cret-value-123")
    monkeypatch.setenv("ODYSSEAN_LOG_LEVEL", "DEBUG")
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "s3cret-value-123" not in result.output
    assert json.loads(result.output)["log_level"] == "DEBUG"
    assert json.loads(result.output)["llm"]["api_key"] == "***"


def test_min_cell_below_floor_is_policy_refusal() -> None:
    """FR-38: --min-cell below 20 without the override is refused with exit 3."""
    result = runner.invoke(app, ["snapshot", "build", "--min-cell", "10"])
    assert result.exit_code == EXIT_POLICY_REFUSAL
    assert "override" in result.output.lower()


def test_min_cell_override_passes_validation() -> None:
    """FR-38: with the override flag the value is accepted and the override is recorded."""
    result = runner.invoke(app, ["snapshot", "build", "--min-cell", "10", "--override-min-cell"])
    assert result.exit_code == EXIT_HARD_FAILURE  # validation passed; no database yet
    assert "min_cell=10" in result.output
    assert "override" in result.output.lower()


def test_min_cell_nonsense_is_usage_error() -> None:
    """A threshold below 1 is a usage error (exit 2)."""
    result = runner.invoke(app, ["snapshot", "build", "--min-cell", "0"])
    assert result.exit_code == 2


def test_min_cell_defaults_to_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without --min-cell the configured ODYSSEAN_SNAPSHOT_MIN_CELL applies."""
    monkeypatch.setenv("ODYSSEAN_SNAPSHOT_MIN_CELL", "35")
    result = runner.invoke(app, ["snapshot", "build"])
    assert "min_cell=35" in result.output


def test_help_carries_the_responsible_use_disclaimer() -> None:
    """THREAT_MODEL 7.2, NFR-9: `--help` states no affiliation, no warranty and the user's duty."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    text = " ".join(result.output.split()).lower()
    assert "no affiliation" in text
    assert "no warranty" in text
    assert "terms" in text


def test_apply_help_states_the_human_submits() -> None:
    """FR-26, NFR-9: `apply --help` says the tool never submits and the user clicks Submit."""
    result = runner.invoke(app, ["apply", "--help"])
    assert result.exit_code == 0
    text = " ".join(result.output.split()).lower()
    assert "never submits" in text
    assert "you click submit" in text
