"""FR-36 (AC-36): the CV tailoring flag is off by default and a stub when on."""

import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from odyssean.cli import EXIT_HARD_FAILURE, app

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
