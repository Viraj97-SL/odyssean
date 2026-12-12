"""FR-10 (AC-10), T-35, C36: a cloud call needs the config flag AND a current consent record."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, select

from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL
from odyssean.config.settings import PrivacySettings, Settings
from odyssean.privacy.consent import (
    CONSENT_TEXT_VERSION,
    ConsentGuard,
    ConsentRefusedError,
    ConsentStore,
    ConsentText,
    cloud_flag_allows,
    consent_text,
)
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import consent as consent_table

NOW = datetime(2026, 12, 12, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    eng = ensure_cv_store(settings)
    migrate_cv_store(eng, settings)
    yield eng
    eng.dispose()


def _guard(
    engine: Engine, answers: list[bool], *, version: str = CONSENT_TEXT_VERSION
) -> tuple[ConsentGuard, list[ConsentText]]:
    shown: list[ConsentText] = []

    def prompt(text: ConsentText) -> bool:
        shown.append(text)
        return answers.pop(0)

    return ConsentGuard(ConsentStore(engine), prompt=prompt, text_version=version), shown


def test_flag_and_consent_both_required(engine: Engine) -> None:
    store = ConsentStore(engine)
    store.grant("gemini", CONSENT_TEXT_VERSION, NOW)
    guard, shown = _guard(engine, [True])
    with pytest.raises(ConsentRefusedError) as caught:  # consent present, flag false
        guard.require("gemini", flag_allows=False, interactive=True, now=NOW)
    assert caught.value.reason == "flag_off"
    assert caught.value.exit_code == EXIT_POLICY_REFUSAL
    assert shown == []  # no prompt when the flag is off
    guard.require("gemini", flag_allows=True, interactive=True, now=NOW)  # both: fine
    assert shown == []


def test_flag_only_prompts_and_yes_records_consent(engine: Engine) -> None:
    guard, shown = _guard(engine, [True])
    guard.require("gemini", flag_allows=True, interactive=True, now=NOW)
    assert len(shown) == 1
    assert shown[0].provider == "gemini"
    assert "gemini" in shown[0].body.lower()
    assert ConsentStore(engine).has_consent("gemini", CONSENT_TEXT_VERSION)


def test_no_aborts_with_exit_3_and_records_nothing(engine: Engine) -> None:
    guard, _ = _guard(engine, [False])
    with pytest.raises(ConsentRefusedError) as caught:
        guard.require("gemini", flag_allows=True, interactive=True, now=NOW)
    assert caught.value.reason == "declined"
    assert caught.value.exit_code == EXIT_POLICY_REFUSAL
    assert not ConsentStore(engine).has_consent("gemini", CONSENT_TEXT_VERSION)


def test_non_interactive_never_grants(engine: Engine) -> None:
    guard, shown = _guard(engine, [True])
    with pytest.raises(ConsentRefusedError) as caught:
        guard.require("gemini", flag_allows=True, interactive=False, now=NOW)
    assert caught.value.reason == "non_interactive"
    assert shown == []
    assert not ConsentStore(engine).has_consent("gemini", CONSENT_TEXT_VERSION)


def test_version_bump_reprompts(engine: Engine) -> None:
    ConsentStore(engine).grant("gemini", "0", NOW)
    guard, shown = _guard(engine, [True], version="1")
    guard.require("gemini", flag_allows=True, interactive=True, now=NOW)
    assert len(shown) == 1


def test_consent_is_per_provider(engine: Engine) -> None:
    ConsentStore(engine).grant("gemini", CONSENT_TEXT_VERSION, NOW)
    guard, shown = _guard(engine, [False])
    with pytest.raises(ConsentRefusedError):
        guard.require("openai", flag_allows=True, interactive=True, now=NOW)
    assert len(shown) == 1


def test_revoke_refuses_later_calls_and_regrant_works(engine: Engine) -> None:
    store = ConsentStore(engine)
    store.grant("gemini", CONSENT_TEXT_VERSION, NOW)
    assert store.revoke("gemini", NOW) == 1
    assert not store.has_consent("gemini", CONSENT_TEXT_VERSION)
    guard, _ = _guard(engine, [])
    with pytest.raises(ConsentRefusedError):
        guard.require("gemini", flag_allows=True, interactive=False, now=NOW)
    store.grant("gemini", CONSENT_TEXT_VERSION, NOW)
    assert store.has_consent("gemini", CONSENT_TEXT_VERSION)
    with engine.connect() as conn:
        assert len(conn.execute(select(consent_table)).all()) == 1


def test_statuses_list_providers_and_dates(engine: Engine) -> None:
    store = ConsentStore(engine)
    store.grant("gemini", CONSENT_TEXT_VERSION, NOW)
    (status,) = store.statuses()
    assert (status.provider, status.text_version, status.revoked) == (
        "gemini",
        CONSENT_TEXT_VERSION,
        False,
    )


def test_cloud_flag_lookup() -> None:
    settings = PrivacySettings(cloud_gemini_allow_redacted_cv_text=True)
    assert cloud_flag_allows(settings, "gemini")
    assert not cloud_flag_allows(settings, "openai")
    assert not cloud_flag_allows(settings, "unknown-provider")


def test_text_names_what_is_and_is_not_sent() -> None:
    text = consent_text("openai")
    assert "openai" in text.body.lower()
    assert "redacted" in text.body.lower()
    assert "name" in text.body.lower()
    assert text.version == CONSENT_TEXT_VERSION
