"""FR-51, NFR-6: the CLI imports a command group only when that command is used."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import typer.main
from typer import _click
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.cli.app import OdysseanGroup

FORBIDDEN_PREFIXES = (
    "odyssean.agents",
    "odyssean.mcp",
    "odyssean.prompts",
    "odyssean.evals",
    "odyssean.cv",
    "odyssean.apply",
    "odyssean.ui",
    "odyssean.profile",
    "odyssean.match",
    "odyssean.privacy",
    "odyssean.llm.factory",
    "odyssean.llm.providers",
    "mcp",
    "pydantic_ai",
    "fastapi",
    "uvicorn",
)
# The weekly pipeline reports LLM usage, so the plain accounting types may load; no provider does.
PROBE = (
    "import json, sys\n"
    "from odyssean.cli import app\n"
    "try:\n"
    "    app(sys.argv[1:], standalone_mode=False)\n"
    "except SystemExit:\n"
    "    pass\n"
    "print(json.dumps(sorted(sys.modules)))\n"
)
ALL_FEATURES = {"ODYSSEAN_FEATURES_CV_MATCHING": "true", "ODYSSEAN_FEATURES_LABELLING": "true"}


def _loaded_modules(args: list[str], tmp_path: Path) -> list[str]:
    env = {
        "PATH": "",
        "SYSTEMROOT": "C:/Windows",
        "ODYSSEAN_DATA_DIR": str(tmp_path),
    }
    done = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [sys.executable, "-c", PROBE, *args],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
        check=True,
    )
    modules: list[str] = json.loads(done.stdout.splitlines()[-1])
    return modules


def _forbidden(modules: list[str]) -> list[str]:
    return [m for m in modules if any(m == p or m.startswith(p + ".") for p in FORBIDDEN_PREFIXES)]


@pytest.mark.parametrize(
    "args",
    [
        ["--help"],
        ["snapshot", "--help"],
        ["run", "--help"],
        ["snapshot", "build", "--help"],
        ["db", "--help"],
        ["db", "migrate"],
        ["config", "show"],
    ],
    ids=lambda a: " ".join(a),
)
def test_weekly_commands_import_no_optional_package(args: list[str], tmp_path: Path) -> None:
    assert _forbidden(_loaded_modules(args, tmp_path)) == []


def test_top_level_help_imports_no_command_group(tmp_path: Path) -> None:
    modules = _loaded_modules(["--help"], tmp_path)
    assert _forbidden(modules) == []
    assert "odyssean.cli.pipeline" not in modules
    assert "odyssean.cli.snapshot" not in modules


def _groups(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    for key, value in ALL_FEATURES.items():
        monkeypatch.setenv(key, value)
    command = typer.main.get_group(app)
    return command.list_commands(_click.Context(command))


def test_every_listed_command_resolves_and_shows_its_own_help(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = _groups(monkeypatch)
    assert names == [entry.name for entry in OdysseanGroup.entries]
    runner = CliRunner()
    for name in names:
        result = runner.invoke(app, [name, "--help"])
        assert result.exit_code == 0, (name, result.output)
        assert "Usage:" in result.output, name


def test_static_help_matches_the_real_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    _groups(monkeypatch)
    command = typer.main.get_group(app)
    assert isinstance(command, OdysseanGroup)
    ctx = _click.Context(command)
    for entry in OdysseanGroup.entries:
        real = command.get_command(ctx, entry.name)
        assert real is not None, entry.name
        first_paragraph = (real.help or "").strip().split("\n\n")[0]
        assert re.sub(r"\s+", " ", first_paragraph) == entry.help, entry.name


def test_gated_groups_stay_hidden_by_default() -> None:
    command = typer.main.get_group(app)
    listed = command.list_commands(_click.Context(command))
    for name in ("cv", "profile", "match", "privacy", "ui"):
        assert name not in listed
        assert command.get_command(_click.Context(command), name) is None
    assert CliRunner().invoke(app, ["cv", "--help"]).exit_code == 2
