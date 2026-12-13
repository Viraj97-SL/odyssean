"""Run CV parsing in a killable subprocess with a JSON-only result channel (FR-1, T-24, T-28).

The child is a fresh interpreter (`-I`: no user site, no PYTHON* variables) started with an
almost empty environment, so API keys never reach a process that opens untrusted files. The parent
enforces a wall-time limit and kills the child on expiry. Errors carry the failure type only,
never child output, because that can contain CV text. The memory cap and the whole-tree kill
(process group or Job Object) are in `sandbox_limits` (C17).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any, Final

from odyssean.cv.sandbox_limits import (
    DEFAULT_MEMORY_MB,
    contain,
    popen_kwargs,
)
from odyssean.domain.errors import CVParseError, CVParseTimeout

MAX_RESULT_BYTES: Final = 16 * 1024 * 1024
_WINDOWS_ENV: Final = ("SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP")


def child_environment() -> dict[str, str]:
    """The only variables the child receives: what the interpreter needs to start."""
    if sys.platform == "win32":
        return {k: os.environ[k] for k in _WINDOWS_ENV if k in os.environ}
    return {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}


def _decode(stdout: bytes, returncode: int) -> dict[str, Any]:
    if len(stdout) > MAX_RESULT_BYTES:
        raise CVParseError("the parser result was too large")
    try:
        message = json.loads(stdout.decode("utf-8").strip().splitlines()[-1])
    except (UnicodeDecodeError, IndexError, json.JSONDecodeError) as exc:
        raise CVParseError(f"the parser exited with code {returncode} and no valid result") from exc
    if not isinstance(message, dict):
        raise CVParseError("the parser result was not an object")
    if "error" in message:
        raise CVParseError(f"the parser job failed: {message['error']}")
    result = message.get("result")
    if returncode != 0 or not isinstance(result, dict):
        raise CVParseError(f"the parser exited with code {returncode}")
    return result


def run_sandboxed(
    job: str,
    payload: dict[str, Any],
    *,
    timeout_s: float,
    memory_mb: int = DEFAULT_MEMORY_MB,
) -> dict[str, Any]:
    """Run the registered `job` on `payload` in a child process; return its JSON result.

    Raises `CVParseTimeout` if the child outlives `timeout_s` (the whole process tree is killed),
    and `CVParseError` for a crash, a memory-cap kill, a malformed or oversized result, an unknown
    job or an unserialisable payload.
    """
    try:
        request = json.dumps({"job": job, "payload": payload}).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise CVParseError("the parser payload is not JSON-serialisable") from exc
    with subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-I", "-m", "odyssean.cv.sandbox_worker", str(memory_mb)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=child_environment(),
        **popen_kwargs(),
    ) as proc:
        guard = contain(proc, memory_mb)
        try:
            stdout, _ = proc.communicate(request, timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            guard.kill_tree()  # before communicate(): a grandchild may hold the pipes open
            proc.kill()
            proc.communicate()
            raise CVParseTimeout(f"the parser exceeded {timeout_s:g}s and was killed") from exc
        finally:
            guard.close()
    return _decode(stdout, proc.returncode)
