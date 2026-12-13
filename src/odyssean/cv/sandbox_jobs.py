"""Jobs the sandbox worker can run, by name (C16).

A job takes the JSON payload and returns JSON-serialisable data. Real extractors (C19, C21) add
themselves to `JOBS`; the self-test jobs below exist so the sandbox can be tested without a
parser. The worker never imports anything the parent names: only keys of this registry run.
"""

from __future__ import annotations

import os
import subprocess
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


def _allocate(payload: dict[str, Any]) -> dict[str, Any]:
    """Hold `mb` megabytes, touching every page (the memory-cap tests)."""
    held = [b"x" * (1024 * 1024) for _ in range(int(payload["mb"]))]
    return {"allocated": len(held)}


def _spawn_grandchild(payload: dict[str, Any]) -> dict[str, Any]:
    """Start a helper that outlives this job unless the whole tree is killed (C17 test)."""
    subprocess.Popen(  # noqa: S603 - fixed argv; test-only job
        [sys.executable, "-I", "-c", payload["code"], payload["path"]]
    )
    time.sleep(3600)
    return {}


def _extract_docx(payload: dict[str, Any]) -> dict[str, Any]:
    from odyssean.cv.extract_docx import extract_docx_job  # needs the `cv` extra: import lazily

    return extract_docx_job(payload)


def _extract_pdf(payload: dict[str, Any]) -> dict[str, Any]:
    from odyssean.cv.extract_pdf import extract_pdf_job  # needs the `cv` extra: import lazily

    return extract_pdf_job(payload)


def _ml_line_probs(payload: dict[str, Any]) -> dict[str, Any]:
    from odyssean.cv.ml.loader import context_job  # opt-in `cv-ml-lite` extra: import lazily

    return context_job(payload)


JOBS: Final[dict[str, Job]] = {
    "echo": _echo,
    "heartbeat": _heartbeat,
    "env_names": _env_names,
    "noisy": _noisy,
    "crash": _crash,
    "raises": _raises,
    "allocate": _allocate,
    "spawn_grandchild": _spawn_grandchild,
    "extract_docx": _extract_docx,
    "extract_pdf": _extract_pdf,
    "ml_line_probs": _ml_line_probs,
}
