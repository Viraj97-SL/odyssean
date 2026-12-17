"""FR-14, FR-57, T-65: the live smoke tests are marked, excluded by default and skip when unset."""

import subprocess
import sys
from pathlib import Path

import pytest

from live_smoke_plan import SMOKE_CALLS, smoke_estimate
from odyssean.config.settings import LLMSettings
from odyssean.llm.live_guard import PriceUnsetError

ROOT = Path(__file__).resolve().parents[2]
LIVE_TESTS = 3


def _pytest(*args: str) -> str:
    env_free = ["--no-cov", "-p", "no:cacheprovider", "-q"]
    done = subprocess.run(  # noqa: S603 - fixed interpreter and argv, no shell
        [sys.executable, "-m", "pytest", "tests/live", *env_free, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={k: v for k, v in __import__("os").environ.items() if not k.startswith("ODYSSEAN_")},
    )
    return done.stdout + done.stderr


def test_estimate_is_priced_from_settings_and_refuses_when_unset() -> None:
    """AC-14: at most four calls; the estimate comes from the configured prices only."""
    priced = LLMSettings(input_usd_per_mtok=1.5, output_usd_per_mtok=7.5)
    estimate = smoke_estimate(priced)
    assert estimate.calls == SMOKE_CALLS == 4
    assert estimate.describe().startswith("estimate: 4 calls, ")
    assert estimate.total_usd == pytest.approx(4 * (3000 * 1.5 + 256 * 7.5) / 1_000_000)
    with pytest.raises(PriceUnsetError):
        smoke_estimate(LLMSettings())


def test_default_run_deselects_the_live_tests() -> None:
    """FR-14: `-m` in addopts excludes them; `-m live` collects exactly the smoke set."""
    default = _pytest("--collect-only")
    assert "test_live_smoke" not in default.replace("deselected", "")
    assert f"no tests collected ({LIVE_TESTS} deselected)" in default
    live = _pytest("--collect-only", "-m", "live")
    assert live.count("test_live_smoke.py::") == LIVE_TESTS


def test_live_tests_skip_cleanly_without_the_opt_ins() -> None:
    """FR-14: no --live, no approval, no provider: every live test skips and none fails."""
    out = _pytest("-m", "live", "-rs")
    assert f"{LIVE_TESTS} skipped" in out
    assert "failed" not in out
    assert "pass --live" in out
