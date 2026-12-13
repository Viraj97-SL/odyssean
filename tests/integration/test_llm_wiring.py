"""FR-10, FR-20, FR-23, FR-28, NFR-5, C40/C55/C61 wiring: the services build the gated client.

The provider is the deterministic stub of `tests/llm_stubs.py`, patched in where the services
build their client; consent, the redaction gate and the call cap are the real ones. No network,
no key. Each stage is reached only when its setting is on and an `LLMAccess` is passed.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cvgen.generate import write_persona

from llm_stubs import StubProvider
from match_seed import seed_jobs
from odyssean.config.settings import (
    CVSettings,
    LLMSettings,
    MatchingSettings,
    PrivacySettings,
    Settings,
)
from odyssean.domain.errors import ProfileNotFound
from odyssean.metrics.personas import PERSONAS
from odyssean.privacy.consent import ConsentRefusedError, ConsentStore, ConsentText, consent_text
from odyssean.privacy.gate import RedactionGate
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import PiiSpan
from odyssean.services import cv as cv_service
from odyssean.services import match as match_service
from odyssean.services.llm import LLMAccess
from odyssean.services.store import cv_engine

NOW = datetime(2026, 12, 13, tzinfo=UTC)


class _NameDetector:
    """Stands in for the GLiNER name model (not installed in CI): finds the persona's name."""

    name = "fake-names"

    def detect(self, text: str) -> list[PiiSpan]:
        at, name = text.find(PERSONAS[0].name), PERSONAS[0].name
        return [PiiSpan(start=at, end=at + len(name), label="person_name")] if at >= 0 else []


OPEN_GATE = RedactionGate(Redactor([_NameDetector()]))
NOBODY = LLMAccess(prompt=lambda _t: False, interactive=False)


@pytest.fixture(scope="module")
def cv_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_persona(PERSONAS[0], tmp_path_factory.mktemp("persona")).pdf


def _settings(
    tmp_path: Path, *, provider: str = "gemini", flag: bool = True, **stages: bool
) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        llm=LLMSettings(provider=provider),
        privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=flag),
        cv=CVSettings(llm_extraction_enabled=stages.get("extract", False)),
        matching=MatchingSettings(
            llm_judge_enabled=stages.get("judge", False),
            llm_rephrase_enabled=stages.get("rephrase", False),
        ),
    )


def _consent(settings: Settings) -> None:
    with cv_engine(settings) as engine:
        ConsentStore(engine).grant("gemini", consent_text("gemini").version, NOW)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> StubProvider:
    stub = StubProvider(lambda _prompt: "{}")
    monkeypatch.setattr("odyssean.privacy.llm.build_llm_client", lambda _settings: stub)
    return stub


def _items(prompt: str) -> dict[str, str]:
    body = prompt.rsplit("BEGIN_UNTRUSTED_DATA", 1)[1].split("\n", 1)[1]
    body = body.rsplit("\nEND_UNTRUSTED_DATA", 1)[0]
    items: dict[str, str] = json.loads(body)["items"]
    return items


def _stored(settings: Settings) -> bool:
    try:
        cv_service.show_profile(settings)
    except ProfileNotFound:
        return False
    return True


# -- C40: cv add ------------------------------------------------------------------------------


def test_cv_add_proposer_is_off_by_default(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    """FR-28: with the setting off no client is built and the provider is never called."""
    settings = _settings(tmp_path)
    result = cv_service.add_cv_file(settings, cv_pdf, llm_access=NOBODY)
    assert result.llm_status is None
    assert provider.received == []


def test_cv_add_without_access_never_calls_the_model(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    result = cv_service.add_cv_file(_settings(tmp_path, extract=True), cv_pdf)
    assert result.llm_status is None
    assert provider.received == []


def test_cv_add_no_consent_refuses_before_storing(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    """FR-10, T-35: no consent record and nobody to ask gives ConsentRefusedError (exit 3), the
    wording is offered to the caller, nothing is stored and nothing is sent."""
    shown: list[str] = []
    access = LLMAccess(lambda _t: False, False, on_refusal=lambda t: shown.append(t.version))
    settings = _settings(tmp_path, extract=True)
    with pytest.raises(ConsentRefusedError) as refused:
        cv_service.add_cv_file(settings, cv_pdf, llm_access=access)
    assert refused.value.reason == "non_interactive"
    assert shown == [consent_text("gemini").version]
    assert provider.received == []
    assert not _stored(settings)


def test_cv_add_flag_off_refuses(tmp_path: Path, cv_pdf: Path, provider: StubProvider) -> None:
    with pytest.raises(ConsentRefusedError) as refused:
        cv_service.add_cv_file(
            _settings(tmp_path, flag=False, extract=True), cv_pdf, llm_access=NOBODY
        )
    assert refused.value.reason == "flag_off"


def test_cv_add_interactive_yes_records_consent_and_proposes(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    """FR-10: an interactive yes records consent; the proposer then runs through the gate."""
    settings = _settings(tmp_path, extract=True)
    provider._reply = lambda _p: json.dumps({"roles": [], "education": [], "skills": []})
    asked: list[str] = []

    def yes(text: ConsentText) -> bool:
        asked.append(text.provider)
        return True

    access = LLMAccess(yes, True)
    result = cv_service.add_cv_file(settings, cv_pdf, llm_access=access, gate=OPEN_GATE)
    assert asked == ["gemini"]
    assert (result.llm_status, result.llm_reason) == ("ok", None)
    assert len(provider.received) == 1
    persona = PERSONAS[0]
    assert persona.name not in provider.received[0]
    assert persona.email not in provider.received[0]
    again = cv_service.add_cv_file(settings, cv_pdf, llm_access=NOBODY, gate=OPEN_GATE)
    assert again.llm_status == "ok"  # consent persisted: nobody was asked


def test_cv_add_bad_answer_keeps_the_deterministic_profile(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    settings = _settings(tmp_path, extract=True)
    _consent(settings)
    provider._reply = lambda _p: "Sure! I added Kubernetes for you."
    result = cv_service.add_cv_file(settings, cv_pdf, llm_access=NOBODY, gate=OPEN_GATE)
    assert result.llm_status == "degraded"
    assert "Kubernetes" not in [s.skill.label for s in result.profile.skills]


def test_cv_add_default_gate_fails_closed_without_a_name_model(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    """FR-9: out of the box (no name model installed) the gate refuses and nothing is sent."""
    settings = _settings(tmp_path, extract=True)
    _consent(settings)
    result = cv_service.add_cv_file(settings, cv_pdf, llm_access=NOBODY)
    assert result.llm_status == "degraded"
    assert provider.received == []


def test_cv_add_with_no_provider_is_skipped(tmp_path: Path, cv_pdf: Path) -> None:
    result = cv_service.add_cv_file(
        _settings(tmp_path, provider="none", extract=True), cv_pdf, llm_access=NOBODY
    )
    assert (result.llm_status, result.llm_reason) == ("skipped", "no LLM provider is configured")


# -- C55: match run ---------------------------------------------------------------------------


def _seeded(settings: Settings, cv_pdf: Path) -> None:
    result = cv_service.add_cv_file(settings, cv_pdf)
    seed_jobs(settings, [s.skill for s in result.profile.skills[:3]])


def test_match_run_judge_only_when_enabled(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    settings = _settings(tmp_path)
    _seeded(settings, cv_pdf)
    match_service.run_matching(settings, llm_access=NOBODY)
    assert provider.received == []


def test_match_run_no_consent_refuses(tmp_path: Path, cv_pdf: Path, provider: StubProvider) -> None:
    settings = _settings(tmp_path, judge=True)
    _seeded(settings, cv_pdf)
    with pytest.raises(ConsentRefusedError):
        match_service.run_matching(settings, llm_access=NOBODY)
    assert provider.received == []


def _judged(outcome: match_service.MatchRunResult) -> str:
    stages = {s["stage"]: s["status"] for s in outcome.outcome.manifest["stages"]}
    return str(stages["judge"])


def test_match_run_judge_scores_are_cached_across_runs(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    """NFR-5, FR-20: the judge runs through the gate; a second run (new objects, as in a new
    process) is answered from the CV store and makes no provider call."""
    settings = _settings(tmp_path, judge=True)
    _seeded(settings, cv_pdf)
    _consent(settings)
    provider._reply = lambda _p: '{"score": 0.7}'
    first = match_service.run_matching(settings, llm_access=NOBODY, gate=OPEN_GATE)
    calls = len(provider.received)
    assert calls >= 1
    assert _judged(first) == "ok"
    second = match_service.run_matching(settings, llm_access=NOBODY, gate=OPEN_GATE)
    assert len(provider.received) == calls
    assert _judged(second) == "ok"


# -- C61: match explain -----------------------------------------------------------------------


def test_explain_rephrase_is_off_by_default(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    settings = _settings(tmp_path)
    _seeded(settings, cv_pdf)
    result = match_service.explain_match(settings, "j-match", llm_access=NOBODY)
    assert result.rephrase_status is None
    assert provider.received == []


def test_explain_rephrase_no_consent_refuses(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    settings = _settings(tmp_path, rephrase=True)
    _seeded(settings, cv_pdf)
    with pytest.raises(ConsentRefusedError):
        match_service.explain_match(settings, "j-match", llm_access=NOBODY)
    assert provider.received == []


def test_explain_rephrase_runs_through_the_gate(
    tmp_path: Path, cv_pdf: Path, provider: StubProvider
) -> None:
    settings = _settings(tmp_path, rephrase=True)
    _seeded(settings, cv_pdf)
    _consent(settings)
    provider._reply = lambda p: json.dumps(
        {"items": [{"id": i, "text": t} for i, t in _items(p).items()]}
    )
    result = match_service.explain_match(settings, "j-match", llm_access=NOBODY, gate=OPEN_GATE)
    assert len(provider.received) == 1
    assert result.rephrase_status == "ok"
    persona = PERSONAS[0]
    assert persona.name not in provider.received[0]
