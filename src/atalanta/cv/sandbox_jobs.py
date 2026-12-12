"""Jobs the sandbox worker can run, by name (C16).

A job takes the JSON payload and returns JSON-serialisable data. Real extractors (C19, C21) add
themselves to `JOBS`; the self-test jobs below exist so the sandbox can be tested without a
parser. The worker never imports anything the parent names: only keys of this registry run.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from typing import Any, Final

Job = Callable[[dict[str, Any]], dict[str, Any]]


def _echo(payload: dict[str, Any]) -> dict[str, Any]:
    return payload


def _heartbeat(payload: dict[str, Any]) -> dict[str, Any]:
    """Append to a file forever; tests use it to see whether the child is still alive."""
    with open(payload["path"], "a", encoding="utf-8") as handle:
        while True:
            handle.write(".")
            handle.flush()
            time.sleep(0.05)


def _env_names(_payload: dict[str, Any]) -> dict[str, Any]:
    return {"names": sorted(os.environ)}


def _noisy(_payload: dict[str, Any]) -> dict[str, Any]:
    sys.stdout.write('{"value": 999}\n')
    return {"value": 7}


def _crash(_payload: dict[str, Any]) -> dict[str, Any]:
    sys.stderr.write("SECRET-CV-TEXT\n")
    os._exit(3)


def _raises(_payload: dict[str, Any]) -> dict[str, Any]:
    raise ValueError("SECRET-CV-TEXT")


JOBS: Final[dict[str, Job]] = {
    "echo": _echo,
    "heartbeat": _heartbeat,
    "env_names": _env_names,
    "noisy": _noisy,
    "crash": _crash,
    "raises": _raises,
}
