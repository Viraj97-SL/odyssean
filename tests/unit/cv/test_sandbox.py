"""FR-1, T-24, T-28, C16: CV parsing runs in a killable subprocess with a JSON-only channel."""

import time
from pathlib import Path

import pytest

from odyssean.cv.sandbox import run_sandboxed
from odyssean.domain.errors import CVParseError, CVParseTimeout


def test_echo_round_trips_json() -> None:
    """The result channel carries JSON data both ways."""
    result = run_sandboxed("echo", {"a": [1, 2], "b": "ü"}, timeout_s=30)
    assert result == {"a": [1, 2], "b": "ü"}


def test_timeout_kills_child_and_main_survives(tmp_path: Path) -> None:
    """AC-1 (second half): a hung parser raises CVParseTimeout, the child stops running, and the
    calling process carries on."""
    beat = tmp_path / "beat.txt"
    started = time.monotonic()
    with pytest.raises(CVParseTimeout):
        run_sandboxed("heartbeat", {"path": str(beat)}, timeout_s=5)
    assert time.monotonic() - started < 20
    assert beat.stat().st_size > 0, "the job really started"
    size = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == size, "the child kept running after the timeout"
    assert run_sandboxed("echo", {"ok": True}, timeout_s=30) == {"ok": True}


def test_child_has_no_secrets_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-28: API keys and other variables of the parent are not passed to the parser."""
    monkeypatch.setenv("ODYSSEAN_LLM_API_KEY", "synthetic-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-secret")
    monkeypatch.setenv("SOME_TOKEN", "synthetic-secret")
    seen = run_sandboxed("env_names", {}, timeout_s=30)["names"]
    assert not {"ODYSSEAN_LLM_API_KEY", "GEMINI_API_KEY", "SOME_TOKEN"} & set(seen)
    assert not any("secret" in name.lower() for name in seen)


def test_stray_stdout_does_not_corrupt_the_result() -> None:
    """A parser that prints to stdout cannot forge or break the JSON result."""
    assert run_sandboxed("noisy", {}, timeout_s=30) == {"value": 7}


def test_crash_is_a_typed_error_without_child_output() -> None:
    """A child that dies abruptly raises CVParseError; its stderr is not echoed (it can hold CV
    text)."""
    with pytest.raises(CVParseError) as info:
        run_sandboxed("crash", {}, timeout_s=30)
    assert "SECRET-CV-TEXT" not in str(info.value)


def test_job_exception_reports_type_only() -> None:
    with pytest.raises(CVParseError) as info:
        run_sandboxed("raises", {}, timeout_s=30)
    assert "ValueError" in str(info.value)
    assert "SECRET-CV-TEXT" not in str(info.value)


def test_unknown_job_and_unserialisable_payload_rejected() -> None:
    with pytest.raises(CVParseError):
        run_sandboxed("no_such_job", {}, timeout_s=30)
    with pytest.raises(CVParseError):
        run_sandboxed("echo", {"x": object()}, timeout_s=30)


GRANDCHILD_LOOP = (
    "import sys,time\n"
    "f=open(sys.argv[1],'a')\n"
    "while True:\n"
    "    f.write('.'); f.flush(); time.sleep(0.05)\n"
)


def test_memory_cap_kills_runaway_child() -> None:
    """NFR-2, T-24: a parser that allocates past the cap fails with CVParseError, the parent
    survives, and a modest allocation under the same cap still works. (POSIX: RLIMIT_AS;
    Windows: Job Object; macOS: RSS watchdog, best effort. The CI matrix runs all three.)"""
    started = time.monotonic()
    with pytest.raises(CVParseError):
        run_sandboxed("allocate", {"mb": 3000}, timeout_s=60, memory_mb=256)
    assert time.monotonic() - started < 50
    assert run_sandboxed("allocate", {"mb": 20}, timeout_s=60, memory_mb=512) == {"allocated": 20}


def test_timeout_kills_grandchildren_too(tmp_path: Path) -> None:
    """T-24: the whole process tree dies on timeout, not only the direct child (a parser such as
    Docling can spawn helpers). POSIX: process group; Windows: Job Object."""
    beat = tmp_path / "grandchild.txt"
    with pytest.raises(CVParseTimeout):
        run_sandboxed(
            "spawn_grandchild",
            {"path": str(beat), "code": GRANDCHILD_LOOP},
            timeout_s=8,
        )
    assert beat.stat().st_size > 0, "the grandchild really ran"
    time.sleep(0.3)  # let any in-flight write land
    size = beat.stat().st_size
    time.sleep(0.6)
    assert beat.stat().st_size == size, "the grandchild outlived the timeout"
