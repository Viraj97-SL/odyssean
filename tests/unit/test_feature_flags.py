"""FR-36 (AC-36): the CV tailoring flag is off by default and a stub when on."""

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest
import typer
import typer.main
from typer.testing import CliRunner

from odyssean.cli import EXIT_HARD_FAILURE, app
from odyssean.cli.gating import GATED_GROUPS, FeatureGatedGroup

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: pytest.TempPathFactory) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(str(tmp_path))


def test_tailoring_not_imported_by_default() -> None:
    """AC-36: with default configuration no tailoring module is imported.

    The third-party `ats_scrapers.scrapers.teamtailor` (an ATS vendor, loaded now that every
    connector is registered) is not CV tailoring and is excluded by name.
    """
    code = (
        "import sys\n"
        "from typer.testing import CliRunner\n"
        "from odyssean.cli import app\n"
        "CliRunner().invoke(app, ['reference', 'status'])\n"
        "CliRunner().invoke(app, ['config', 'show'])\n"
        "bad = sorted(m for m in sys.modules if 'tailor' in m.lower() and "
        "not m.startswith('ats_scrapers.'))\n"
        "print(bad)\n"
        "sys.exit(1 if bad else 0)\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("ODYSSEAN_")}
    result = subprocess.run(  # noqa: S603 - fixed argv, our own interpreter
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_flag_true_exits_not_implemented(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-36: features.cv_tailoring=true exits 1 with a clear message, for any command."""
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_TAILORING", "true")
    result = runner.invoke(app, ["reference", "status"])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "not implemented in this version" in result.output


def test_flag_false_does_not_block(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-36: the default configuration runs commands normally."""
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_TAILORING", "false")
    result = runner.invoke(app, ["reference", "status"])
    assert result.exit_code == 0


# --- SPEC-002 FR-37 / C03: CV matching gate and the no-tailoring-writes guarantee ---

SRC = Path(__file__).resolve().parents[2] / "src" / "odyssean"
CV_PACKAGES = ("cv", "match", "explain", "ui")
# Only these modules may write to the CV store: FR-1 (ingest), profile persistence, and FR-7
# (deletion), and match result persistence with dismiss/save marks (FR-30, C57).
CV_STORE_WRITERS = frozenset(
    {
        "cv/ingest.py",
        "cv/profile_store.py",
        "cv/delete.py",
        "match/results.py",
        "match/judge_cache.py",
    }
)
CV_STORE_MODULES = frozenset({"odyssean.storage.cv_store", "odyssean.storage.cv_tables"})
FILE_WRITE_CALLS = frozenset({"write_bytes", "write_text", "unlink", "rmtree", "copyfile", "copy2"})


def _gated_app() -> typer.Typer:
    app = typer.Typer(cls=FeatureGatedGroup)
    for name in (*GATED_GROUPS, "db"):
        sub = typer.Typer()
        sub.command("ping")(lambda: None)
        app.add_typer(sub, name=name)
    return app


def _command_names(app: typer.Typer) -> set[str]:
    group = typer.main.get_command(app)
    return set(group.list_commands(typer.Context(group)))  # type: ignore[attr-defined]


def test_cv_groups_hidden_when_matching_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-37: with features.cv_matching=false the CV groups are not listed or runnable."""
    app = _gated_app()
    assert _command_names(app) == {"db"}
    result = runner.invoke(app, ["cv", "ping"])
    assert result.exit_code != 0
    assert "No such command" in result.output


def test_cv_groups_shown_when_matching_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-37: the flag reveals exactly cv, profile, match, privacy and ui."""
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    app = _gated_app()
    assert _command_names(app) == {"db", *GATED_GROUPS}
    assert set(GATED_GROUPS) == {"cv", "profile", "match", "privacy", "ui"}
    assert runner.invoke(app, ["cv", "ping"]).exit_code == 0


def test_real_app_help_hides_gated_groups_by_default() -> None:
    """The shipped app lists no gated group in its help when the flag is off."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in GATED_GROUPS:
        assert f" {name} " not in result.output


def test_tailoring_flag_still_not_implemented_with_matching_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-37: enabling matching does not enable tailoring; the stub still refuses to run."""
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_TAILORING", "true")
    result = runner.invoke(app, ["reference", "status"])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "not implemented in this version" in result.output


def test_tailoring_module_not_imported() -> None:
    """FR-37: even with cv_matching on, no tailoring module is imported."""
    code = (
        "import sys\n"
        "from typer.testing import CliRunner\n"
        "from odyssean.cli import app\n"
        "CliRunner().invoke(app, ['--help'])\n"
        "CliRunner().invoke(app, ['config', 'show'])\n"
        "sys.exit(1 if [m for m in sys.modules if 'tailor' in m.lower() and "
        "not m.startswith('ats_scrapers.')] else 0)\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("ODYSSEAN_")}
    env["ODYSSEAN_FEATURES_CV_MATCHING"] = "true"
    result = subprocess.run(  # noqa: S603 - fixed argv, our own interpreter
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _violations(path: Path) -> list[str]:
    rel = path.relative_to(SRC).as_posix()
    if rel in CV_STORE_WRITERS:
        return []
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and (node.module or "") in CV_STORE_MODULES:
            found.append(f"{rel}: imports {node.module}")
        elif isinstance(node, ast.Import):
            found += [f"{rel}: imports {a.name}" for a in node.names if a.name in CV_STORE_MODULES]
        elif isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name in FILE_WRITE_CALLS:
                found.append(f"{rel}:{node.lineno}: calls {name}")
    return found


def test_cv_tailoring_never_writes() -> None:
    """AC-37: no module in cv, match, explain or ui writes to the CV store or a file, except the
    named FR-1 and FR-7 modules."""
    files = [p for pkg in CV_PACKAGES for p in (SRC / pkg).rglob("*.py") if (SRC / pkg).is_dir()]
    assert files, "the scan must cover at least the cv package"
    assert [v for p in files for v in _violations(p)] == []


def test_static_scan_detects_a_writer(tmp_path: Path) -> None:
    """The scan itself works: a module that imports the store or writes a file is reported."""
    bad = SRC / "cv" / "_probe_tmp.py"
    bad.write_text(
        "from odyssean.storage.cv_store import ensure_cv_store\n"
        "def f(p):\n    p.write_bytes(b'x')\n",
        encoding="utf-8",
    )
    try:
        found = _violations(bad)
    finally:
        bad.unlink()
    assert len(found) == 2
