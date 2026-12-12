"""FR-26, AC-26 (A16): responsible-use acknowledgement and the feature flag."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine

from odyssean.apply.ack import (
    NOTICE_TEXT,
    NOTICE_VERSION,
    AckStore,
    ApplyRefusedError,
    gate_apply_command,
)
from odyssean.apply.store.migrate import upgrade_apply_store
from odyssean.config.settings import FeatureSettings

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    eng = create_engine(f"sqlite:///{(tmp_path / 'apply.db').as_posix()}")
    upgrade_apply_store(eng, snapshot_dir=tmp_path / "snap")
    return eng


def _gate(
    engine: Engine, *, enabled: bool = True, interactive: bool, answer: bool = True
) -> list[str]:
    shown: list[str] = []
    gate_apply_command(
        enabled=enabled,
        store=AckStore(engine, clock=lambda: NOW),
        interactive=interactive,
        show=shown.append,
        confirm=lambda: answer,
    )
    return shown


def test_feature_default_is_off_and_every_command_says_disabled(engine: Engine) -> None:
    """FR-26: `features.assisted_apply` defaults to false; the gate refuses with exit 3."""
    assert FeatureSettings().assisted_apply is False
    with pytest.raises(ApplyRefusedError, match="feature disabled") as caught:
        _gate(engine, enabled=False, interactive=True)
    assert caught.value.exit_code == 3


def test_notice_content() -> None:
    lowered = NOTICE_TEXT.lower()
    for phrase in ("human-approved", "low-volume", "linkedin", "indeed", "responsible"):
        assert phrase in lowered


def test_first_run_shows_notice_and_stores_version(engine: Engine) -> None:
    shown = _gate(engine, interactive=True)
    assert shown == [NOTICE_TEXT]
    assert AckStore(engine).is_acknowledged(NOTICE_VERSION)
    assert _gate(engine, interactive=True) == []  # acknowledged: not shown again


def test_non_interactive_first_run_refused(engine: Engine) -> None:
    with pytest.raises(ApplyRefusedError) as caught:
        _gate(engine, interactive=False)
    assert caught.value.exit_code == 3
    assert not AckStore(engine).is_acknowledged(NOTICE_VERSION)


def test_declined_acknowledgement_refused_and_not_stored(engine: Engine) -> None:
    with pytest.raises(ApplyRefusedError):
        _gate(engine, interactive=True, answer=False)
    assert not AckStore(engine).is_acknowledged(NOTICE_VERSION)


def test_non_interactive_passes_once_acknowledged(engine: Engine) -> None:
    _gate(engine, interactive=True)
    assert _gate(engine, interactive=False) == []


def test_new_notice_version_needs_new_acknowledgement(engine: Engine) -> None:
    store = AckStore(engine, clock=lambda: NOW)
    store.acknowledge("0")
    assert store.is_acknowledged("0")
    assert not store.is_acknowledged(NOTICE_VERSION)
    store.acknowledge("0")  # idempotent
