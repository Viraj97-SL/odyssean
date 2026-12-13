"""FR-3, FR-7, FR-9 (A06, A07; open.py follow-up): the real opener built from policy and profile.

A launch spy stands in for Playwright; no browser starts and no site is reached.
"""

from pathlib import Path
from typing import Any

import pytest

from odyssean.apply.allowlist import Allowlist
from odyssean.apply.browser import PlaywrightOpener
from odyssean.apply.launch import ALLOWED_KWARGS, build_launch_spec
from odyssean.apply.profile_dir import ProfileFactory

HARNESS = Allowlist([], localhost_harness=True)
REAL = Allowlist(["boards.example.test"])


class SpyContext:
    def __init__(self, spy: "Spy") -> None:
        self.spy = spy
        self.pages = [object()]
        self.closed = False

    def new_page(self) -> object:
        return object()

    def close(self) -> None:
        self.closed = True
        self.spy.events.append("context_closed")


class Spy:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.events: list[str] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.profile_existed = False
        self.chromium = self

    def start(self) -> "Spy":
        self.events.append("started")
        return self

    def stop(self) -> None:
        self.events.append("stopped")

    def launch_persistent_context(self, user_data_dir: str, **kwargs: Any) -> SpyContext:
        self.calls.append((user_data_dir, kwargs))
        self.profile_existed = Path(user_data_dir).is_dir()
        if self.fail:
            raise OSError("no display")
        return SpyContext(self)


def _opener(tmp_path: Path, spy: Spy) -> PlaywrightOpener:
    return PlaywrightOpener(ProfileFactory(tmp_path / "profiles"), playwright_factory=lambda: spy)


def test_launches_headed_with_policy_kwargs_only(tmp_path: Path) -> None:
    """FR-3, FR-7: the persistent context gets exactly the policy kwargs, headed by default."""
    spy = Spy()
    spec = build_launch_spec("https://boards.example.test/apply", REAL)

    session = _opener(tmp_path, spy)(spec)

    ((profile_dir, kwargs),) = spy.calls
    assert kwargs == spec.playwright_kwargs()
    assert kwargs["headless"] is False
    assert set(kwargs) <= ALLOWED_KWARGS
    assert spy.profile_existed
    assert Path(profile_dir).parent == tmp_path / "profiles"
    session.close()


def test_headless_only_when_the_localhost_spec_says_so(tmp_path: Path) -> None:
    """FR-3: the opener never decides headless itself; it follows the spec."""
    spy = Spy()
    spec = build_launch_spec("http://127.0.0.1:9/x", HARNESS, harness_headless=True)

    _opener(tmp_path, spy)(spec).close()

    assert spy.calls[0][1]["headless"] is True


def test_close_closes_context_stops_playwright_and_deletes_profile(tmp_path: Path) -> None:
    """FR-9: the throwaway profile is deleted when the session closes."""
    spy = Spy()
    session = _opener(tmp_path, spy)(build_launch_spec("https://boards.example.test/a", REAL))
    profile_dir = Path(spy.calls[0][0])
    assert profile_dir.is_dir()

    session.close()
    session.close()  # idempotent

    assert not profile_dir.exists()
    assert spy.events == ["started", "context_closed", "stopped"]


def test_launch_failure_cleans_up_and_reraises(tmp_path: Path) -> None:
    """FR-9: a failed launch leaves no profile directory and no running Playwright."""
    spy = Spy(fail=True)

    with pytest.raises(OSError, match="no display"):
        _opener(tmp_path, spy)(build_launch_spec("https://boards.example.test/a", REAL))

    assert list((tmp_path / "profiles").iterdir()) == []
    assert spy.events == ["started", "stopped"]


def test_profile_is_bound_to_the_start_host(tmp_path: Path) -> None:
    """FR-9: one host per profile."""
    spy = Spy()
    session = _opener(tmp_path, spy)(build_launch_spec("https://boards.example.test/a", REAL))
    marker = (Path(spy.calls[0][0]) / ".odyssean-profile").read_text(encoding="utf-8")
    assert "boards.example.test" in marker
    session.close()
