"""FR-54, FR-56, NFR-9: CI gates run from replay, offline and without secrets (L89, L90)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


@pytest.fixture(scope="module")
def jobs() -> dict[str, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    found: dict[str, Any] = loaded["jobs"]
    return found


def _job_text(job: dict[str, Any]) -> str:
    return yaml.safe_dump(job)


def test_eval_gate_job_exists(jobs: dict[str, Any]) -> None:
    """FR-54, NFR-9: a job runs `eval gate` from replay with no secrets and no provider key."""
    job = jobs["eval-gate"]
    runs = "\n".join(str(step.get("run", "")) for step in job["steps"])
    assert "eval gate" in runs
    assert "test_eval_gate.py" in runs
    assert "test_gate_tolerances_locked.py" in runs
    text = _job_text(job)
    assert "secrets." not in text
    assert "env" not in job
    assert not any("env" in step for step in job["steps"])
    assert "pull_request" not in text
    assert "if" not in job, "the gate runs on every event, including pull requests"


def test_required_jobs_are_kept(jobs: dict[str, Any]) -> None:
    """NFR-4: adding gates never removes an existing job."""
    kept = {
        "test",
        "apply-safety",
        "base-install",
        "docker",
        "postgres",
        "audit-all-extras",
        "extras-and-models",
        "secrets",
    }
    assert kept <= set(jobs)
