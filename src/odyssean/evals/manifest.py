"""The run manifest: everything needed to rerun an arm and to tell what produced a number (FR-15).

Git facts come from the repository the code runs in. The EXP document must be committed: its
blob hash is read from `HEAD`, so the manifest names the document as committed before the run
(FR-20). Nothing here reads posting or CV text.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from odyssean.evals.prereg import decision_rule_hash

LOCK_FILENAME = "uv.lock"


class ManifestError(Exception):
    """A manifest field could not be determined; the run must not start."""


class RunManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    experiment: str
    arm: str
    git_commit: str
    dirty: bool
    uv_lock_hash: str
    python: str
    os: str
    hardware_class: str
    seeds: dict[str, int]
    data_hashes: dict[str, str]
    models: dict[str, str]  # arm component -> "model id@revision"
    prompt_hashes: dict[str, str]
    command: str
    exp_blob_hash: str
    decision_rule_hash: str
    # Settings that change behaviour (mode, thinking level, output cap); empty for older runs.
    run_settings: dict[str, str | int | None] = Field(default_factory=dict)


def _git(repo: Path, *args: str) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", *args],  # noqa: S607 - git on PATH
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ManifestError(f"git {' '.join(args)} failed in {repo}") from exc
    return done.stdout.strip()


def default_hardware_class() -> str:
    """A coarse, comparable label: OS, CPU architecture, logical cores, GPU tool present."""
    gpu = "gpu" if shutil.which("nvidia-smi") else "nogpu"
    return f"{platform.system().lower()}-{platform.machine().lower()}-{os.cpu_count()}cpu-{gpu}"


def _committed_blob(repo: Path, exp_doc: Path) -> str:
    relative = exp_doc.resolve().relative_to(repo.resolve()).as_posix()
    try:
        return _git(repo, "rev-parse", f"HEAD:{relative}")
    except ManifestError as exc:
        raise ManifestError(f"the EXP document {relative} is not committed") from exc


def collect_manifest(
    *,
    repo_root: Path,
    exp_doc: Path,
    experiment: str,
    arm: str,
    seeds: dict[str, int],
    data_hashes: dict[str, str],
    models: dict[str, str],
    prompt_hashes: dict[str, str],
    command: str,
    hardware_class: str | None = None,
    run_settings: dict[str, str | int | None] | None = None,
) -> RunManifest:
    lock = repo_root / LOCK_FILENAME
    if not lock.is_file():
        raise ManifestError(f"{LOCK_FILENAME} not found in {repo_root}")
    return RunManifest(
        experiment=experiment,
        arm=arm,
        git_commit=_git(repo_root, "rev-parse", "HEAD"),
        dirty=bool(_git(repo_root, "status", "--porcelain")),
        uv_lock_hash=hashlib.sha256(lock.read_bytes()).hexdigest(),
        python=platform.python_version(),
        os=platform.platform(),
        hardware_class=hardware_class or default_hardware_class(),
        seeds=dict(seeds),
        data_hashes=dict(data_hashes),
        models=dict(models),
        prompt_hashes=dict(prompt_hashes),
        command=command,
        exp_blob_hash=_committed_blob(repo_root, exp_doc),
        decision_rule_hash=decision_rule_hash(exp_doc.read_text(encoding="utf-8")),
        run_settings=dict(run_settings or {}),
    )
