"""Resource limits and tree-kill for the parse sandbox (C17, NFR-2, T-24).

Per OS:
- Linux: the child lowers its own `RLIMIT_AS` to the cap at start-up; the parent starts it in a new
  session so a timeout kills the whole process group.
- Windows: the parent puts the child in a Job Object (`ctypes`) with a job-wide memory limit and
  kill-on-close; terminating the job kills grandchildren too. The child is assigned before the
  request is written to its stdin, so it cannot start parsing outside the job.
- macOS: `RLIMIT_AS` is not reliably enforced, so the child tries it and a parent-side watchdog
  polls the resident set size and kills the group above the cap. Best effort, a weaker guarantee
  than the other two (PLAN-002 risk 7).
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
from typing import Any, Final, Protocol

from odyssean.domain.errors import CVParseError

DEFAULT_MEMORY_MB: Final = 2048
_MIB: Final = 1024 * 1024
_WATCHDOG_INTERVAL_S: Final = 0.2


class Containment(Protocol):
    """What the parent keeps for one sandboxed child."""

    def kill_tree(self) -> None: ...

    def close(self) -> None: ...


def popen_kwargs() -> dict[str, Any]:
    """Extra `Popen` arguments that make the child a killable group leader (POSIX)."""
    return {} if sys.platform == "win32" else {"start_new_session": True}


def apply_child_memory_cap(memory_mb: int) -> None:
    """Called first thing in the child. POSIX address-space limit; Windows uses the Job Object."""
    if sys.platform == "win32":
        return
    import resource

    limit = memory_mb * _MIB
    with contextlib.suppress(ValueError, OSError):  # macOS may refuse; the RSS watchdog covers it
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


class _PosixContainment:
    def __init__(self, proc: subprocess.Popen[bytes], memory_mb: int) -> None:
        self._pid = proc.pid
        self._stop = threading.Event()
        self._watchdog: threading.Thread | None = None
        if sys.platform == "darwin":
            self._watchdog = threading.Thread(
                target=self._watch, args=(memory_mb * 1024,), daemon=True
            )
            self._watchdog.start()

    def _rss_kb(self) -> int:
        out = subprocess.run(  # noqa: S603 - fixed argv
            ["ps", "-o", "rss=", "-p", str(self._pid)],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        return int(out) if out.isdigit() else 0

    def _watch(self, limit_kb: int) -> None:
        while not self._stop.wait(_WATCHDOG_INTERVAL_S):
            if self._rss_kb() > limit_kb:
                self.kill_tree()
                return

    def kill_tree(self) -> None:
        if sys.platform == "win32":  # never built there; keeps type checking honest
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):  # already gone
            os.killpg(self._pid, signal.SIGKILL)

    def close(self) -> None:
        self._stop.set()
        if self._watchdog is not None:
            self._watchdog.join(timeout=1)
        self.kill_tree()  # stragglers a parser left behind


def contain(proc: subprocess.Popen[bytes], memory_mb: int) -> Containment:
    """Apply the parent-side containment to a freshly started child."""
    if sys.platform == "win32":
        from odyssean.cv.sandbox_windows import JobContainment

        try:
            return JobContainment(proc.pid, memory_mb * _MIB)
        except OSError as exc:
            proc.kill()
            raise CVParseError("could not place the parser in a Job Object") from exc
    return _PosixContainment(proc, memory_mb)
