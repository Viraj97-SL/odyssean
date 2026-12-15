"""FR-51, NFR-6, AC-53: the weekly snapshot path and its image carry no agent, MCP or prompt code.

Three checks: a fresh interpreter importing every module of the snapshot path loads no agent, MCP
or prompt module; a static scan finds no such import in those packages; and the image recipe
installs only the `postgres` extra and runs only the weekly commands.
"""

import ast
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import odyssean

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = Path(odyssean.__file__).parent
SNAPSHOT_PATH_PACKAGES = (
    "snapshot",
    "delivery",
    "pipeline",
    "normalise",
    "dedup",
    "connectors",
    "storage",
    "domain",
    "config",
)
FORBIDDEN = ("odyssean.agents", "odyssean.mcp", "odyssean.prompts", "pydantic_ai", "mcp")
IMAGE_EXTRAS = {"postgres"}
WEEKLY_COMMANDS = ("odyssean db migrate", "odyssean employers seed", "odyssean run --weekly")
PROBE = (
    "import importlib, pkgutil, sys\n"
    f"for name in {SNAPSHOT_PATH_PACKAGES!r}:\n"
    "    pkg = importlib.import_module('odyssean.' + name)\n"
    "    for m in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + '.'):\n"
    "        if '.migrations' not in m.name:  # alembic env scripts only run under alembic\n"
    "            importlib.import_module(m.name)\n"
    f"bad = sorted(m for m in sys.modules if m.split('.')[0] in {{'mcp', 'pydantic_ai'}}\n"
    "             or m.startswith(('odyssean.agents', 'odyssean.mcp', 'odyssean.prompts')))\n"
    "print(','.join(bad))\n"
)


CLI_FORBIDDEN = (
    *FORBIDDEN,
    "odyssean.evals",
    "odyssean.cv",
    "odyssean.apply",
    "odyssean.ui",
    "odyssean.llm.factory",
    "odyssean.llm.providers",
)
CLI_PROBE = (
    "import sys\n"
    "from odyssean.cli import app\n"
    "try:\n"
    "    app(sys.argv[1:], standalone_mode=False)\n"
    "except SystemExit:\n"
    "    pass\n"
    f"forbidden = {CLI_FORBIDDEN!r}\n"
    "bad = sorted(m for m in sys.modules\n"
    "             if any(m == p or m.startswith(p + '.') for p in forbidden))\n"
    "print('LOADED:' + ','.join(bad))\n"
)


def _is_forbidden(name: str) -> bool:
    return any(name == p or name.startswith(p + ".") for p in FORBIDDEN)


def test_image_and_imports_clean() -> None:
    """FR-51 / AC-53: no import, no dependency and no entrypoint step reaches agents or MCP."""
    probe = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [sys.executable, "-I", "-c", PROBE],
        capture_output=True,
        text=True,
        check=True,
        timeout=180,
    )
    assert probe.stdout.strip() == "", f"loaded at runtime: {probe.stdout.strip()}"

    for package in SNAPSHOT_PATH_PACKAGES:
        for source in sorted((PACKAGE_ROOT / package).rglob("*.py")):
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                names = (
                    [node.module]
                    if isinstance(node, ast.ImportFrom) and node.module
                    else [a.name for a in node.names]
                    if isinstance(node, ast.Import)
                    else []
                )
                for name in names:
                    assert not _is_forbidden(name), f"{source.relative_to(PACKAGE_ROOT)}: {name}"

    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--all-extras" not in dockerfile
    extras = set(re.findall(r"--extra\s+([A-Za-z0-9_-]+)", dockerfile))
    assert extras == IMAGE_EXTRAS, f"the image installs extras {sorted(extras)}"
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    base = " ".join(project["dependencies"]).casefold()
    assert "mcp" not in base
    assert "pydantic-ai" not in base
    agent_extras = {
        name for name in project["optional-dependencies"] if name.startswith(("agents", "mcp"))
    }
    assert agent_extras
    assert not (agent_extras & extras)

    weekly = (REPO_ROOT / "docker" / "weekly.sh").read_text(encoding="utf-8")
    commands = [
        line for line in weekly.splitlines() if line.strip().startswith(("odyssean", "exec"))
    ]
    assert commands
    for line in commands:
        assert any(line.replace("exec ", "").strip().startswith(c) for c in WEEKLY_COMMANDS), line
    assert "agent" not in weekly
    assert 'ENTRYPOINT ["odyssean-weekly"]' in dockerfile


@pytest.mark.parametrize("command", WEEKLY_COMMANDS)
def test_weekly_cli_commands_load_no_agent_code(command: str) -> None:
    """FR-51 at the CLI: resolving a weekly command (the `odyssean` entry point) stays clean.

    The package-level probe above walks the snapshot-path packages; this one goes through the
    real Typer app, which used to import every command group eagerly.
    """
    args = [*command.split()[1:], "--help"]
    probe = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [sys.executable, "-I", "-c", CLI_PROBE, *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=180,
    )
    loaded = probe.stdout.splitlines()[-1]
    assert loaded == "LOADED:", f"`{command}` {loaded}"
