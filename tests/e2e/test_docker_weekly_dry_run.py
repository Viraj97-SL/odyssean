"""FR-45 (AC-45): the weekly image is small, non-root, uv-built and runs with SQLite and no keys.

The structural tests always run. The `docker` test builds the image and runs it; it needs a Docker
daemon, so it is excluded from the default run and executed by the CI `docker` job.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
WEEKLY = (ROOT / "docker" / "weekly.sh").read_text(encoding="utf-8")
FORBIDDEN_EXTRAS = {"ml", "cv", "torch", "all"}
IMAGE = "odyssean-weekly-test"


def _extras_in_dockerfile() -> set[str]:
    return set(re.findall(r"--extra\s+(\S+)", DOCKERFILE))


def test_image_installs_only_extras_the_weekly_needs() -> None:
    """The image installs the base plus declared, non-heavy extras (no torch, ml or cv)."""
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    available = set(declared["project"]["optional-dependencies"])
    extras = _extras_in_dockerfile()
    assert extras <= available
    assert not extras & FORBIDDEN_EXTRAS
    assert "--all-extras" not in DOCKERFILE
    assert "--no-dev" in DOCKERFILE


def test_image_is_slim_uv_based_and_runs_as_a_numeric_non_root_user() -> None:
    from_lines = re.findall(r"^FROM\s+(\S+)", DOCKERFILE, flags=re.MULTILINE)
    assert from_lines
    assert all("slim" in image for image in from_lines)
    assert "uv sync" in DOCKERFILE
    assert "--frozen" in DOCKERFILE or "UV_FROZEN=1" in DOCKERFILE
    user = re.findall(r"^USER\s+(\S+)", DOCKERFILE, flags=re.MULTILINE)[-1]
    assert re.fullmatch(r"[1-9]\d*(:[1-9]\d*)?", user), "USER must be a numeric non-root id"


def test_weekly_seeds_employers_after_migrate_and_before_the_run() -> None:
    """A fresh DB has no employers, so every ATS connector would fetch nothing (T78)."""
    migrate = WEEKLY.index("odyssean db migrate")
    seed = WEEKLY.index("odyssean employers seed")
    run = WEEKLY.index("exec odyssean run --weekly")
    assert migrate < seed < run


def test_entrypoint_runs_the_weekly_command_and_sends_only_when_asked() -> None:
    assert 'ENTRYPOINT ["odyssean-weekly"]' in DOCKERFILE
    assert "odyssean db migrate" in WEEKLY
    assert WEEKLY.count("exec odyssean run --weekly") == 2
    send_branch, default_branch = WEEKLY.split("fi\n", 1)
    assert "--confirm" in send_branch
    assert "--confirm" not in default_branch
    assert "ODYSSEAN_WEEKLY_SEND" in WEEKLY
    assert "set -eu" in WEEKLY


def test_build_context_excludes_secrets_and_local_data() -> None:
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
    assert {".env", ".git", "data", "tests"} <= set(ignored)
    assert "COPY . " not in DOCKERFILE


def test_compose_example_is_locked_down_and_holds_no_secrets() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.example.yml").read_text(encoding="utf-8"))
    service = compose["services"]["weekly"]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["environment"]["ODYSSEAN_WEEKLY_SEND"] == "false"
    text = (ROOT / "docker-compose.example.yml").read_text(encoding="utf-8")
    assert not re.search(r"(KEY|PASSWORD|TOKEN|SECRET)\s*:", text)


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(["docker", "info"], capture_output=True, check=False)  # noqa: S607
    return probe.returncode == 0


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["docker", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
    )


@pytest.mark.docker
@pytest.mark.skipif(not _docker_ready(), reason="no Docker daemon")
def test_image_builds_and_runs_without_keys_as_non_root() -> None:
    """AC-45: the image builds, migrates a SQLite database with no keys and lists the sources."""
    built = _run("build", "--tag", IMAGE, ".")
    assert built.returncode == 0, built.stderr[-2000:]
    who = _run("run", "--rm", "--entrypoint", "id", IMAGE, "-u")
    assert who.stdout.strip() == "10001"
    migrated = _run("run", "--rm", "--entrypoint", "odyssean", IMAGE, "db", "migrate")
    assert migrated.returncode == 0, migrated.stderr[-2000:]
    sources = _run("run", "--rm", "--entrypoint", "odyssean", IMAGE, "sources", "list")
    assert sources.returncode == 0, sources.stderr[-2000:]
    assert "greenhouse" in sources.stdout
