"""Throwaway browser profile (FR-9; AC-9; T-19).

Each run gets a brand-new Chromium user-data directory, bound to one host, seeded with
preferences that block downloads, geolocation, camera, microphone, notifications and clipboard,
and with no extensions, credentials or cookies. It is deleted at the end of the run, and any
directory left behind by a killed run is deleted at the next start. A run holds an OS file lock
on its directory for as long as it lives; the lock disappears with the process, which is how a
crashed run is told apart from a live one without pid guessing.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Final

from atalanta.apply.allowlist import LOCALHOSTS
from atalanta.apply.hosts import is_valid_hostname, normalise_host

MARKER: Final = ".atalanta-profile"
LOCK_NAME: Final = ".atalanta-profile.lock"
RUN_PREFIX: Final = "run-"
BLOCK: Final = 2  # Chromium content-setting value for "block"
DENIED_PERMISSIONS: Final = (
    "downloads",
    "geolocation",
    "camera",
    "microphone",
    "notifications",
    "clipboard",
)


class ProfileRefused(ValueError):  # noqa: N818 - a refusal, not an error condition
    """The profile request is outside the policy."""


def blocked_content_settings() -> dict[str, int]:
    """Chromium `default_content_setting_values` keys, all set to block."""
    keys = (
        "geolocation",
        "media_stream_camera",
        "media_stream_mic",
        "notifications",
        "automatic_downloads",
        "clipboard",
        "popups",
        "midi_sysex",
        "usb_guard",
        "serial_guard",
        "bluetooth_guard",
        "sensors",
    )
    return dict.fromkeys(keys, BLOCK)


def _preferences() -> dict[str, Any]:
    return {
        "profile": {
            "default_content_setting_values": blocked_content_settings(),
            "password_manager_enabled": False,
        },
        "credentials_enable_service": False,
        "download": {"prompt_for_download": True, "default_directory": ""},
        "safebrowsing": {"enabled": True},
    }


# ---- cross-platform exclusive lock held for the life of a run ----


def _try_lock(handle: IO[bytes]) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle: IO[bytes]) -> None:
    with contextlib.suppress(OSError):
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _rmtree(path: Path) -> None:
    """Delete a directory tree, never following symlinks; retry read-only files on Windows."""
    if path.is_symlink():
        path.unlink()
        return

    def _retry(func: Callable[[str], object], name: str, _exc: object) -> None:
        os.chmod(name, stat.S_IWRITE)
        func(name)

    shutil.rmtree(path, onexc=_retry)


class ThrowawayProfile:
    def __init__(self, path: Path, host: str, lock: IO[bytes]) -> None:
        self.path = path
        self.host = host
        self._lock: IO[bytes] | None = lock

    def permits_host(self, host: str) -> bool:
        """A profile serves one host only, so cookies never cross hosts."""
        return normalise_host(host) == self.host

    def cleanup(self) -> None:
        if self._lock is not None:
            _unlock(self._lock)
            self._lock.close()
            self._lock = None
        if self.path.exists() or self.path.is_symlink():
            _rmtree(self.path)

    def __enter__(self) -> ThrowawayProfile:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.cleanup()


class ProfileFactory:
    def __init__(self, root: Path) -> None:
        self._root = root

    def create(self, host: str) -> ThrowawayProfile:
        host = normalise_host(host)
        if not (is_valid_hostname(host) or host in LOCALHOSTS):
            raise ProfileRefused(f"not a bare hostname: {host[:40]!r}")
        self._root.mkdir(parents=True, exist_ok=True)
        self.sweep_stale()
        path = self._root / f"{RUN_PREFIX}{uuid.uuid4().hex}"
        path.mkdir(mode=0o700)
        (path / MARKER).write_text(json.dumps({"host": host}), encoding="utf-8")
        default = path / "Default"
        default.mkdir(mode=0o700)
        (default / "Preferences").write_text(json.dumps(_preferences()), encoding="utf-8")
        lock = (path / LOCK_NAME).open("wb")
        lock.write(b"0")
        lock.flush()
        if not _try_lock(lock):  # cannot happen for a brand-new uuid directory
            lock.close()
            raise ProfileRefused("could not lock the new profile")
        return ThrowawayProfile(path, host, lock)

    def sweep_stale(self) -> list[Path]:
        """Delete run directories of dead runs (lock free). Live and foreign ones stay."""
        swept: list[Path] = []
        if not self._root.is_dir():
            return swept
        for path in sorted(self._root.iterdir()):
            if self._is_ours(path) and self._is_stale(path):
                _rmtree(path)
                swept.append(path)
        return swept

    @staticmethod
    def _is_ours(path: Path) -> bool:
        if path.is_symlink():
            return path.name.startswith(RUN_PREFIX)
        return path.is_dir() and path.name.startswith(RUN_PREFIX) and (path / MARKER).is_file()

    @staticmethod
    def _is_stale(path: Path) -> bool:
        lock_file = path / LOCK_NAME
        if path.is_symlink() or not lock_file.exists():
            return True
        try:
            with lock_file.open("r+b") as handle:
                if not _try_lock(handle):
                    return False
                _unlock(handle)
                return True
        except OSError:
            return False  # cannot open (held elsewhere): treat as live
