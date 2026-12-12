"""Entry point of the sandbox child process (C16): `python -I -m atalanta.cv.sandbox_worker`.

Reads one JSON request from stdin, runs the named job, writes one JSON line to the real stdout.
Anything a job prints goes to stderr instead, so it cannot forge or corrupt the result.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from atalanta.cv.sandbox_jobs import JOBS
from atalanta.cv.sandbox_limits import apply_child_memory_cap

EXIT_JOB_FAILED = 2


def _reply(channel: Any, body: dict[str, Any]) -> None:
    channel.write(json.dumps({"result": body}) + "\n")
    channel.flush()


def main() -> int:
    if len(sys.argv) > 1:
        apply_child_memory_cap(int(sys.argv[1]))
    channel = sys.stdout
    sys.stdout = sys.stderr  # stray prints never reach the result channel
    request = json.loads(sys.stdin.read())
    job = JOBS.get(request.get("job", ""))
    if job is None:
        channel.write(json.dumps({"error": "UnknownJob"}) + "\n")
        return EXIT_JOB_FAILED
    try:
        body = job(request.get("payload", {}))
    except Exception as exc:  # noqa: BLE001 - process boundary: report the type, never the text
        channel.write(json.dumps({"error": type(exc).__name__}) + "\n")
        return EXIT_JOB_FAILED
    _reply(channel, body)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
