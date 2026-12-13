"""FR-10, AC-10, C89: versioned per-provider consent text; a version bump re-prompts."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from odyssean.config.settings import Settings
from odyssean.privacy import providers
from odyssean.privacy.consent import ConsentGuard, ConsentStore, ConsentText, consent_text
from odyssean.privacy.providers import PROVIDER_IDS, UnknownProviderError, provider_entry
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store

NOW = datetime(2026, 12, 13, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    eng = ensure_cv_store(settings)
    migrate_cv_store(eng, settings)
    yield eng
    eng.dispose()


def test_catalogue_lists_gemini_openai_compatible_and_local() -> None:
    assert set(PROVIDER_IDS) == {"gemini", "openai", "local"}
    assert provider_entry("local").kind == "local"
    assert provider_entry("gemini").kind == provider_entry("openai").kind == "cloud"


def test_unknown_provider_is_refused() -> None:
    with pytest.raises(UnknownProviderError):
        provider_entry("nope")


def test_text_names_provider_and_version_bump_reprompts(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = consent_text("gemini")
    assert "gemini" in text.body.lower()
    assert text.version == provider_entry("gemini").consent_version
    assert text.sent
    assert text.not_sent
    for line in (*text.sent, *text.not_sent):
        assert line in text.body  # the shared wording is exactly what the prompt shows

    store = ConsentStore(engine)
    store.grant("gemini", text.version, NOW)
    shown: list[ConsentText] = []

    def prompt(t: ConsentText) -> bool:
        shown.append(t)
        return True

    guard = ConsentGuard(store, prompt=prompt)
    guard.require("gemini", flag_allows=True, interactive=True, now=NOW)
    assert shown == []  # current version already consented

    bumped = provider_entry("gemini").model_copy(update={"consent_version": "2"})
    monkeypatch.setitem(providers.CATALOGUE, "gemini", bumped)
    guard.require("gemini", flag_allows=True, interactive=True, now=NOW)
    assert [t.version for t in shown] == ["2"]  # re-prompted with the new version
    assert store.has_consent("gemini", "2")


def test_texts_differ_per_provider_and_local_sends_nothing_off_machine() -> None:
    assert consent_text("gemini").body != consent_text("openai").body
    local = consent_text("local")
    assert "this machine" in local.body.lower()
    assert consent_text("openai").not_sent
