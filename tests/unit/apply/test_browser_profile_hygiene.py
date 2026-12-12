"""A07 (FR-9; AC-9; T-19): throwaway profile per run, cleaned at end and after a crash."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from atalanta.apply.profile_dir import (
    DENIED_PERMISSIONS,
    ProfileFactory,
    ProfileRefused,
    blocked_content_settings,
)

CRASH_SCRIPT = """
import os, sys
from pathlib import Path
from atalanta.apply.profile_dir import ProfileFactory
profile = ProfileFactory(Path(sys.argv[1])).create("jobs.lever.co")
(profile.path / "Default" / "Cookies").write_text("session=abc")
print(profile.path, flush=True)
os._exit(9)  # killed: no cleanup, no atexit
"""


def test_profile_is_fresh_per_run_and_has_only_seed_files(tmp_path: Path) -> None:
    """FR-9: a new directory each run holding only the preference seed and our marker."""
    factory = ProfileFactory(tmp_path)
    with factory.create("jobs.lever.co") as one, factory.create("jobs.lever.co") as two:
        assert one.path != two.path
        files = sorted(
            p.relative_to(one.path).as_posix() for p in one.path.rglob("*") if p.is_file()
        )
        assert files == [".atalanta-profile", ".atalanta-profile.lock", "Default/Preferences"]
        assert not list((one.path).glob("**/Cookies*"))
        assert not list((one.path).glob("Extensions*"))


def test_preferences_deny_every_listed_permission(tmp_path: Path) -> None:
    """FR-9: downloads, geolocation, camera, microphone, notifications and clipboard are blocked."""
    with ProfileFactory(tmp_path).create("jobs.lever.co") as profile:
        prefs = json.loads((profile.path / "Default" / "Preferences").read_text(encoding="utf-8"))
    settings = prefs["profile"]["default_content_setting_values"]
    assert set(settings) == set(blocked_content_settings())
    assert all(value == 2 for value in settings.values())  # 2 = block
    assert prefs["download"]["prompt_for_download"] is True
    assert prefs["download"]["default_directory"] == ""
    assert {
        "downloads",
        "geolocation",
        "camera",
        "microphone",
        "notifications",
        "clipboard",
    } <= set(DENIED_PERMISSIONS)
    assert prefs["credentials_enable_service"] is False
    assert prefs["profile"]["password_manager_enabled"] is False


def test_cleanup_deletes_and_is_idempotent(tmp_path: Path) -> None:
    profile = ProfileFactory(tmp_path).create("jobs.lever.co")
    assert profile.path.is_dir()
    profile.cleanup()
    profile.cleanup()
    assert not profile.path.exists()


def _enter_and_fail(factory: ProfileFactory, seen: list[Path]) -> None:
    with factory.create("jobs.lever.co") as profile:
        seen.append(profile.path)
        raise RuntimeError("boom")


def test_context_manager_cleans_up_on_exception(tmp_path: Path) -> None:
    seen: list[Path] = []
    with pytest.raises(RuntimeError):
        _enter_and_fail(ProfileFactory(tmp_path), seen)
    assert len(seen) == 1
    assert not seen[0].exists()


def test_killed_run_cleaned_at_next_start(tmp_path: Path) -> None:
    """FR-9 (T-19): a run killed without cleanup leaves no profile after the next start."""
    result = subprocess.run(  # noqa: S603 - fixed argv, our own interpreter and script
        [sys.executable, "-c", CRASH_SCRIPT, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 9, result.stderr
    leftover = Path(result.stdout.strip())
    assert (leftover / "Default" / "Cookies").is_file()  # the crash left cookies behind
    with ProfileFactory(tmp_path).create("jobs.ashbyhq.com") as fresh:
        assert not leftover.exists()  # swept on the next start, before the new profile exists
        assert fresh.path.is_dir()
        assert not (fresh.path / "Default" / "Cookies").exists()  # nothing carried over


def test_live_profile_of_another_run_is_not_swept(tmp_path: Path) -> None:
    held = ProfileFactory(tmp_path).create("jobs.lever.co")
    try:
        swept = ProfileFactory(tmp_path).sweep_stale()
        assert held.path not in swept
        assert held.path.is_dir()
    finally:
        held.cleanup()


def test_sweep_ignores_foreign_directories(tmp_path: Path) -> None:
    """Only directories we created (marker present, our name pattern) are ever deleted."""
    foreign = tmp_path / "run-notours"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("precious")
    other = tmp_path / "documents"
    other.mkdir()
    (other / ".atalanta-profile").write_text("")
    ProfileFactory(tmp_path).sweep_stale()
    assert (foreign / "keep.txt").is_file()
    assert other.is_dir()


def test_symlinked_run_dir_is_unlinked_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("precious")
    root = tmp_path / "profiles"
    root.mkdir()
    try:
        (root / "run-link").symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not permitted here")
    ProfileFactory(root).sweep_stale()
    assert (target / "keep.txt").is_file()


@pytest.mark.parametrize("host", ["", "jobs.lever.co/x", "https://jobs.lever.co", "a b", "../x"])
def test_bad_host_refused(tmp_path: Path, host: str) -> None:
    with pytest.raises(ProfileRefused):
        ProfileFactory(tmp_path).create(host)


def test_profile_records_its_single_host(tmp_path: Path) -> None:
    """FR-9: no cookies between hosts, so a profile is bound to exactly one host."""
    with ProfileFactory(tmp_path).create("Jobs.Lever.co") as profile:
        assert profile.host == "jobs.lever.co"
        assert (
            json.loads((profile.path / ".atalanta-profile").read_text())["host"] == "jobs.lever.co"
        )
        assert profile.permits_host("jobs.lever.co")
        assert not profile.permits_host("boards.greenhouse.io")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes only")
def test_profile_dir_is_owner_only(tmp_path: Path) -> None:
    with ProfileFactory(tmp_path).create("jobs.lever.co") as profile:
        assert profile.path.stat().st_mode & 0o777 == 0o700
