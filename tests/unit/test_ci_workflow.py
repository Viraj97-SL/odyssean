"""NFR-2, NFR-6, NFR-7: the CI workflow has the required jobs, steps and hardening."""

import re
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
SHA_PIN = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}(\s+#.*)?$")


@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _run_text(job: dict[str, Any]) -> str:
    return "\n".join(str(step.get("run", "")) for step in job["steps"])


def test_workflow_parses_and_triggers(workflow: dict[str, Any]) -> None:
    triggers = cast("dict[Any, Any]", workflow)[True]  # YAML 1.1: `on` is True
    assert "pull_request" in triggers
    assert "push" in triggers


def test_minimal_token_permissions(workflow: dict[str, Any]) -> None:
    """T-29: default token is read-only."""
    assert workflow["permissions"] == {"contents": "read"}


def test_matrix_covers_three_oses_on_python_312(workflow: dict[str, Any]) -> None:
    matrix = workflow["jobs"]["test"]["strategy"]["matrix"]
    assert set(matrix["os"]) == {"ubuntu-latest", "windows-latest", "macos-latest"}
    assert matrix["python-version"] == ["3.12"]


def test_required_quality_steps_present(workflow: dict[str, Any]) -> None:
    text = _run_text(workflow["jobs"]["test"])
    for needle in (
        "ruff check",
        "ruff format --check",
        "mypy",
        "pytest",
        "--cov",
        "pip-audit",
        "licence_gate",
        "diff-cover",
    ):
        assert needle in text, needle


def test_gitleaks_job_present(workflow: dict[str, Any]) -> None:
    uses = [step.get("uses", "") for step in workflow["jobs"]["secrets"]["steps"]]
    assert any(u.startswith("gitleaks/gitleaks-action@") for u in uses)


def test_base_install_only_job(workflow: dict[str, Any]) -> None:
    """NFR-6: the base install works with no extras and no dev group."""
    text = _run_text(workflow["jobs"]["base-install"])
    assert "--no-dev" in text
    assert "--all-extras" not in text
    assert "import odyssean" in text


def test_every_action_pinned_by_sha(workflow: dict[str, Any]) -> None:
    """T-29: third-party actions are pinned to a full commit SHA."""
    for name, job in workflow["jobs"].items():
        for step in job["steps"]:
            uses = step.get("uses")
            if uses:
                assert SHA_PIN.match(uses), f"{name}: {uses}"


def test_stealth_tooling_guard_runs_on_full_and_base_installs(workflow: dict[str, Any]) -> None:
    """ADR-0003 (3), T-30: CI fails if cloakbrowser or httpcloak could be installed."""
    for job in ("test", "base-install"):
        assert "check_no_stealth_extras.py" in _run_text(workflow["jobs"][job]), job


def test_postgres_service_container_job(workflow: dict[str, Any]) -> None:
    """FR-29 (AC-29): the storage suite runs against a PostgreSQL service container."""
    job = workflow["jobs"]["postgres"]
    assert job["services"]["postgres"]["image"].startswith("postgres:")
    assert job["env"]["ODYSSEAN_TEST_POSTGRES_URL"].startswith("postgresql://")
    run_text = _run_text(job)
    assert "--extra postgres" in run_text  # C86: light install, no torch
    assert "--all-extras" not in run_text
    assert "-m postgres" in run_text
    assert "password" not in str(job).lower()  # no credentials in the workflow (gitleaks, T-18)


def test_licence_gate_export_includes_extras(workflow: dict[str, Any]) -> None:
    """NFR-2, T-47: runtime status (so the LGPL rule) covers packages from every extra."""
    assert (
        "--all-extras"
        in _run_text(workflow["jobs"]["test"]).split("licence_gate")[0].splitlines()[-1]
    )


def test_chromium_installed_in_test_job(workflow: dict[str, Any]) -> None:
    """A07 follow-up: the browser tests run on every OS instead of skipping."""
    assert "playwright install" in _run_text(workflow["jobs"]["test"])


def test_apply_safety_job_gates_the_apply_extra(workflow: dict[str, Any]) -> None:
    """A67 (NFR-2, NFR-8; T-47): extra-only install, denylist, audit, licence gate, mock tests."""
    text = _run_text(workflow["jobs"]["apply-safety"])
    assert "uv sync --extra apply" in text
    assert "--all-extras" not in text
    for needle in (
        "check_no_stealth_denylist.py",
        "check_no_stealth_extras.py",
        "pip-audit",
        "licence_gate",
        "--extra apply",
        "playwright install",
        "tests/e2e/apply",
    ):
        assert needle in text, needle


def test_docker_job_lints_and_builds_the_weekly_image(workflow: dict[str, Any]) -> None:
    """T78: CI builds and runs the image (the `docker` marker is excluded from the main job)."""
    steps = workflow["jobs"]["docker"]["steps"]
    commands = " ".join(step.get("run", "") for step in steps)
    assert "hadolint" in commands
    assert "-m docker" in commands


def _install_line(job: dict[str, Any]) -> str:
    return next(
        str(step["run"]) for step in job["steps"] if str(step.get("run", "")).startswith("uv sync")
    )


def test_default_jobs_use_a_light_install(workflow: dict[str, Any]) -> None:
    """NFR-6, C86: the jobs that run on every pull request install no cv/ml extra (no torch)."""
    for name in ("test", "docker", "postgres"):
        line = _install_line(workflow["jobs"][name])
        assert "--all-extras" not in line, name
        assert "--extra cv" not in line, name
        assert "--extra ml" not in line, name
    assert "--extra ui" in _install_line(workflow["jobs"]["test"])


def test_heavy_job_is_opt_in(workflow: dict[str, Any]) -> None:
    """C86: model-sized work (all extras, slow tests, size measurement) never runs by default."""
    job = workflow["jobs"]["extras-and-models"]
    condition = job["if"]
    assert "workflow_dispatch" in condition
    assert "schedule" in condition
    assert "run-heavy" in condition
    text = _run_text(job)
    assert "uv sync --all-extras" in text
    assert "-m slow" in text
    assert "GITHUB_STEP_SUMMARY" in text  # sizes are recorded (Docling environment included)
    assert "tools/docling-env" in text
    assert "licence_gate" in text
    triggers = cast("dict[Any, Any]", workflow)[True]
    assert "schedule" in triggers
    assert "workflow_dispatch" in triggers


def test_audit_covers_all_extras_and_docling_env(workflow: dict[str, Any]) -> None:
    """C86, T-29: pip-audit runs over the locked set of every extra without installing them."""
    text = _run_text(workflow["jobs"]["audit-all-extras"])
    assert "uv export" in text
    assert "--all-extras" in text
    assert "pip-audit" in text
    assert "--no-deps" in text
    assert "tools/docling-env" in text


def test_licence_gate_checks_model_licences() -> None:
    """C86: the gate script that CI runs also reads the pinned model manifest."""
    source = (WORKFLOW.parents[2] / "scripts" / "licence_gate.py").read_text(encoding="utf-8")
    assert "check_models" in source
    assert "models_manifest.json" in source
