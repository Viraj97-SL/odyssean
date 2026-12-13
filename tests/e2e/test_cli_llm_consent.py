"""FR-10, FR-29, T-35, C89, C40/C55/C61: the CLI asks for consent before an optional LLM stage.

A non-interactive run (no terminal, as in CI or cron) with a stage enabled and no consent record
shows the versioned consent wording and exits 3, as `privacy consent` does; nothing is stored or
sent. The stub provider replaces the adapter; no network and no key.
"""

from pathlib import Path

import pytest
from cvgen.generate import write_persona
from typer.testing import CliRunner

from llm_stubs import StubProvider
from match_seed import seed_jobs
from odyssean.cli import EXIT_HARD_FAILURE, app
from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL
from odyssean.config.settings import load_settings
from odyssean.metrics.personas import PERSONAS
from odyssean.privacy.consent import consent_text
from odyssean.services.cv import show_profile

runner = CliRunner()
CLOUD_ENV = {
    "ODYSSEAN_LLM_PROVIDER": "gemini",
    "ODYSSEAN_PRIVACY_CLOUD_GEMINI_ALLOW_REDACTED_CV_TEXT": "true",
}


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


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> StubProvider:
    stub = StubProvider(lambda _prompt: "{}")
    monkeypatch.setattr("odyssean.privacy.llm.build_llm_client", lambda _settings: stub)
    return stub


def _enable(monkeypatch: pytest.MonkeyPatch, **extra: str) -> None:
    for key, value in {**CLOUD_ENV, **extra}.items():
        monkeypatch.setenv(key, value)


def _assert_consent_wording_shown(output: str) -> None:
    text = consent_text("gemini")
    assert "will be sent" in output
    assert text.sent[0] in output
    assert "odyssean privacy consent gemini" in output


def test_cv_add_without_consent_exits_3_and_shows_the_wording(
    data_dir: Path, cv_pdf: Path, provider: StubProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable(monkeypatch, ODYSSEAN_CV_LLM_EXTRACTION_ENABLED="true")
    result = runner.invoke(app, ["cv", "add", str(cv_pdf)], input="y\n")
    assert result.exit_code == EXIT_POLICY_REFUSAL
    _assert_consent_wording_shown(result.output)
    assert provider.received == []
    assert runner.invoke(app, ["cv", "show"]).exit_code == EXIT_HARD_FAILURE  # nothing stored


def test_cv_add_with_consent_reports_the_stage_status(
    data_dir: Path, cv_pdf: Path, provider: StubProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With consent, the default gate (no name model installed) refuses: degraded, exit 0."""
    _enable(monkeypatch, ODYSSEAN_CV_LLM_EXTRACTION_ENABLED="true")
    monkeypatch.setenv("ODYSSEAN_PRIVACY_CLOUD_GEMINI_ALLOW_REDACTED_CV_TEXT", "true")
    granted = runner.invoke(app, ["privacy", "consent", "gemini"], input="y\n")
    assert granted.exit_code == 0, granted.output
    result = runner.invoke(app, ["cv", "add", str(cv_pdf)])
    assert result.exit_code == 0, result.output
    assert "LLM field proposer: degraded" in result.output
    assert provider.received == []


def test_cv_add_stage_off_needs_no_consent(
    data_dir: Path, cv_pdf: Path, provider: StubProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable(monkeypatch)
    result = runner.invoke(app, ["cv", "add", str(cv_pdf)])
    assert result.exit_code == 0, result.output
    assert "LLM field proposer" not in result.output


@pytest.mark.parametrize(
    ("setting", "command"),
    [
        ("ODYSSEAN_MATCHING_LLM_JUDGE_ENABLED", ["match", "run"]),
        ("ODYSSEAN_MATCHING_LLM_REPHRASE_ENABLED", ["match", "explain", "j-match"]),
    ],
)
def test_match_stages_without_consent_exit_3(
    data_dir: Path,
    cv_pdf: Path,
    provider: StubProvider,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    command: list[str],
) -> None:
    assert runner.invoke(app, ["cv", "add", str(cv_pdf)]).exit_code == 0
    _, profile = show_profile(load_settings())
    seed_jobs(load_settings(), [s.skill for s in profile.skills[:3]])
    _enable(monkeypatch, **{setting: "true"})
    result = runner.invoke(app, command)
    assert result.exit_code == EXIT_POLICY_REFUSAL
    _assert_consent_wording_shown(result.output)
    assert provider.received == []
