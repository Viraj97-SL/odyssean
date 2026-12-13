"""FR-29 (AC-29), FR-32, FR-7, FR-9, C69: the cv and profile CLI groups on a synthetic CV.

The CLI is a thin wrapper over `odyssean.services`; every test runs against a throwaway data
directory with the matching feature flag on. The CV is a synthetic persona, never real data.
"""

import socket
from pathlib import Path
from typing import Any

import pytest
from cvgen.generate import write_persona
from typer.testing import CliRunner

from match_seed import seed_jobs
from odyssean.cli import EXIT_HARD_FAILURE, app
from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL
from odyssean.config.settings import load_settings
from odyssean.metrics.personas import PERSONAS
from odyssean.services.cv import show_profile

runner = CliRunner()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(directory))
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    monkeypatch.chdir(tmp_path)
    return directory


@pytest.fixture(scope="module")
def cv_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_persona(PERSONAS[0], tmp_path_factory.mktemp("persona")).pdf


def _ok(*args: str, input_text: str | None = None) -> str:
    result = runner.invoke(app, list(args), input=input_text)
    assert result.exit_code == 0, result.output
    return result.output


def test_cv_add_show_edit_delete(data_dir: Path, cv_pdf: Path) -> None:
    """FR-29, FR-7, FR-6: add (parse report), show, edit, re-add asks, delete --verify."""
    added = _ok("cv", "add", str(cv_pdf))
    assert "fields extracted" in added.lower()
    shown = _ok("cv", "show")
    assert "Skills" in shown
    assert "Kubernetes" not in _ok("profile", "skills", "list")

    assert "added" in _ok("profile", "skills", "add", "Kubernetes").lower()
    assert "Kubernetes" in _ok("profile", "skills", "list")
    assert "removed" in _ok("profile", "skills", "remove", "Kubernetes").lower()
    assert "Kubernetes" not in _ok("profile", "skills", "list")

    assert "removed role 0" in _ok("cv", "edit", "--remove-role", "0").lower()

    again = runner.invoke(app, ["cv", "add", str(cv_pdf)], input="n\n")
    assert again.exit_code == EXIT_HARD_FAILURE
    assert "edits" in again.output.lower()
    assert "fields extracted" in _ok("cv", "add", str(cv_pdf), "--yes").lower()

    deleted = _ok("cv", "delete", "--verify", "--yes")
    assert "no artefacts remain" in deleted.lower()
    gone = runner.invoke(app, ["cv", "show"])
    assert gone.exit_code == EXIT_HARD_FAILURE
    assert "no cv" in gone.output.lower()


def test_prefs_set_and_unknown_skill_fails(data_dir: Path, cv_pdf: Path) -> None:
    """FR-5, FR-6: preferences are stored; removing an unknown skill is a clean error."""
    _ok("cv", "add", str(cv_pdf))
    out = _ok("profile", "prefs", "set", "--location", "London", "--salary-floor", "60000")
    assert "preferences saved" in out.lower()
    assert "60000" in _ok("cv", "show")
    missing = runner.invoke(app, ["profile", "skills", "remove", "Nonexistent Thing"])
    assert missing.exit_code == EXIT_HARD_FAILURE
    assert "no such skill" in missing.output.lower()


def test_redact_preview_makes_no_network_call(
    data_dir: Path, cv_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-9, T-34: the preview is local; any socket use fails the test."""
    _ok("cv", "add", str(cv_pdf))

    def _no_network(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("network call during redact-preview")

    monkeypatch.setattr(socket, "socket", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    out = _ok("cv", "redact-preview")
    assert "@" not in out
    assert "[EMAIL" in out.upper()


def test_cv_add_rejects_bad_file(data_dir: Path, tmp_path: Path) -> None:
    """FR-1: a file that is not a PDF or DOCX is refused with exit 1 and a reason."""
    bad = tmp_path / "cv.txt"
    bad.write_text("hello", encoding="utf-8")
    result = runner.invoke(app, ["cv", "add", str(bad)])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "pdf" in result.output.lower()


def test_cv_add_then_match_run_then_explain(data_dir: Path, cv_pdf: Path) -> None:
    """AC-29, AC-25, FR-23, FR-24: add a CV, run a match, list it, explain a job with gaps."""
    persona = PERSONAS[0]
    _ok("cv", "add", str(cv_pdf))
    _, profile = show_profile(load_settings())
    seed_jobs(load_settings(), [s.skill for s in profile.skills[:3]])

    ran = _ok("match", "run")
    assert "j-match" in ran
    assert ran.index("j-match") < ran.index("j-other")
    assert "j-match" in _ok("match", "list")

    explained = _ok("match", "explain", "j-match")
    assert "Matched skills:" in explained
    assert "faithfulness" not in explained  # nothing needed dropping
    assert "Kubernetes" in explained.split("Gaps")[1]
    assert persona.name not in explained
    assert persona.email not in explained
    missing = runner.invoke(app, ["match", "explain", "nope"])
    assert missing.exit_code == EXIT_HARD_FAILURE


def test_match_run_without_jobs_database_is_a_clear_error(data_dir: Path, cv_pdf: Path) -> None:
    """FR-29: no jobs table gives exit 1 and a hint, not a traceback."""
    _ok("cv", "add", str(cv_pdf))
    result = runner.invoke(app, ["match", "run"])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "db init" in result.output


def test_match_commands_need_a_cv(data_dir: Path) -> None:
    result = runner.invoke(app, ["match", "run"])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "no cv" in result.output.lower()


def test_privacy_consent_and_revoke(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-10, AC-10: no flag exits 3; with the flag, yes records and revoke removes consent."""
    refused = runner.invoke(app, ["privacy", "consent", "gemini"], input="y\n")
    assert refused.exit_code == EXIT_POLICY_REFUSAL
    monkeypatch.setenv("ODYSSEAN_PRIVACY_CLOUD_GEMINI_ALLOW_REDACTED_CV_TEXT", "true")
    declined = runner.invoke(app, ["privacy", "consent", "gemini"], input="n\n")
    assert declined.exit_code == EXIT_POLICY_REFUSAL
    assert "recorded" in _ok("privacy", "consent", "gemini", input_text="y\n")
    assert "already" in _ok("privacy", "consent", "gemini")
    assert "revoked" in _ok("privacy", "revoke", "gemini")
    assert "no active" in _ok("privacy", "revoke", "gemini")
    assert runner.invoke(app, ["privacy", "consent", "nope"]).exit_code == EXIT_HARD_FAILURE


def test_match_dismiss_save_unmark(data_dir: Path, cv_pdf: Path) -> None:
    """FR-30, FR-32: dismiss hides a job from the default list, save keeps it, unmark restores."""
    _ok("cv", "add", str(cv_pdf))
    _, profile = show_profile(load_settings())
    seed_jobs(load_settings(), [s.skill for s in profile.skills[:3]])
    _ok("match", "run")

    assert "dismissed" in _ok("match", "dismiss", "j-match").lower()
    assert "j-match" not in _ok("match", "list")
    assert "j-match" in _ok("match", "list", "--dismissed")
    assert "saved" in _ok("match", "save", "j-match").lower()
    assert "j-match" in _ok("match", "list", "--saved")
    assert "mark removed" in _ok("match", "unmark", "j-match").lower()
    assert "j-match" in _ok("match", "list")
    unknown = runner.invoke(app, ["match", "dismiss", "no-such-job"])
    assert unknown.exit_code == EXIT_HARD_FAILURE
