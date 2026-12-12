"""FR-22, AC-22 (A11): append-only hash-chained audit log; verify names the first bad record."""

import os
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import Engine, create_engine, select, text, update

from atalanta.apply.audit import (
    EVENT_TYPES,
    GENESIS_HASH,
    AuditLog,
    restrict_to_owner,
    value_hash,
)
from atalanta.apply.store.migrate import upgrade_apply_store
from atalanta.apply.store.tables import applications, audit_log

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = "app-1"


def _engine(tmp_path: Path, name: str = "apply.db") -> Engine:
    engine = create_engine(f"sqlite:///{(tmp_path / name).as_posix()}")
    upgrade_apply_store(engine, snapshot_dir=tmp_path / "snap")
    with engine.begin() as conn:
        conn.execute(
            applications.insert().values(
                application_id=APP,
                job_id="job-1",
                employer="Northwind Analytics",
                source_channel="greenhouse",
                ats="greenhouse",
                state="planned",
                created_at=NOW,
                updated_at=NOW,
            )
        )
    return engine


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return _engine(tmp_path)


def _log(engine: Engine, *, plain: bool = False) -> AuditLog:
    return AuditLog(engine, store_plain_values=plain, clock=lambda: NOW)


def test_every_event_type_chains_and_verifies(engine: Engine) -> None:
    """AC-22: every FR-22 event type is accepted and the whole chain verifies."""
    log = _log(engine)
    for kind in EVENT_TYPES:
        log.append(APP if kind not in {"cap_change"} else None, kind, meta={"k": kind})
    result = log.verify()
    assert result.ok
    assert result.checked == len(EVENT_TYPES)
    assert result.first_bad_seq is None


def test_unknown_event_type_rejected(engine: Engine) -> None:
    with pytest.raises(ValueError, match="event type"):
        _log(engine).append(APP, "made_up")


def test_first_record_links_to_genesis(engine: Engine) -> None:
    record = _log(engine).append(APP, "plan_created")
    assert record.prev_hash == GENESIS_HASH


def test_flip_one_byte_fails_naming_record(engine: Engine) -> None:
    """AC-22: flipping a byte in the middle record fails verify and names that record."""
    log = _log(engine)
    seqs = [log.append(APP, "field_filled", values={"v": f"value-{i}"}).seq for i in range(5)]
    with engine.begin() as conn:
        raw = conn.execute(
            select(audit_log.c.payload).where(audit_log.c.seq == seqs[2])
        ).scalar_one()
        tampered = dict(raw)
        tampered["meta"] = {"x": "y"}
        conn.execute(update(audit_log).where(audit_log.c.seq == seqs[2]).values(payload=tampered))
    result = log.verify()
    assert not result.ok
    assert result.first_bad_seq == seqs[2]


def test_deleting_a_record_is_detected(engine: Engine) -> None:
    log = _log(engine)
    seqs = [log.append(APP, "refusal").seq for _ in range(4)]
    with engine.begin() as conn:
        conn.execute(audit_log.delete().where(audit_log.c.seq == seqs[1]))
    result = log.verify()
    assert not result.ok
    assert result.first_bad_seq == seqs[2]


def test_values_hashed_by_default_and_plain_on_opt_in(engine: Engine, tmp_path: Path) -> None:
    """FR-22: hashes by default; plain values only through the config opt-in."""
    secret = "CANARY-jane.doe@example.org"
    hashed = _log(engine).append(APP, "field_filled", values={"email": secret})
    assert secret not in str(hashed.payload)
    assert hashed.payload["values"]["email"] == value_hash(secret)

    other = _engine(tmp_path, "plain.db")
    plain = _log(other, plain=True).append(APP, "field_filled", values={"email": secret})
    assert plain.payload["values"]["email"] == secret
    assert _log(other, plain=True).verify().ok


def test_application_filter_and_system_records(engine: Engine) -> None:
    log = _log(engine)
    log.append(APP, "plan_created")
    log.append(None, "cap_change", meta={"daily_cap": 2})
    assert [r.event_type for r in log.records(APP)] == ["plan_created"]
    assert [r.event_type for r in log.records()] == ["plan_created", "cap_change"]


def test_empty_log_verifies(engine: Engine) -> None:
    assert _log(engine).verify().ok


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_owner_only_permissions(tmp_path: Path) -> None:
    path = tmp_path / "apply.db"
    path.write_bytes(b"")
    os.chmod(path, 0o644)
    restrict_to_owner(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_restrict_to_owner_tolerates_missing_file(tmp_path: Path) -> None:
    restrict_to_owner(tmp_path / "absent.db")


_events = st.lists(
    st.tuples(
        st.sampled_from(EVENT_TYPES),
        st.dictionaries(st.text(min_size=1, max_size=5), st.text(max_size=20), max_size=3),
    ),
    min_size=1,
    max_size=8,
)


@given(events=_events, data=st.data())
@settings(
    max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
def test_chain_property_any_tamper_is_caught(
    events: list[tuple[str, dict[str, str]]],
    data: st.DataObject,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Property: a clean chain verifies; changing any one record is caught at that record."""
    engine = _engine(tmp_path_factory.mktemp("prop"))
    log = _log(engine)
    seqs = [log.append(APP, kind, values=vals).seq for kind, vals in events]
    assert log.verify().ok
    target = data.draw(st.sampled_from(seqs))
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE audit_log SET event_type = 'tampered' WHERE seq = :s"), {"s": target}
        )
    result = log.verify()
    assert not result.ok
    assert result.first_bad_seq == target
    engine.dispose()


# --- A12: application-log canary -------------------------------------------------------------

CANARIES = ("CANARY-jane.doe@example.org", "CANARY-07700900123", "CANARY-Northwind-secret-answer")


def test_canaries_absent_from_structured_logs(tmp_path: Path) -> None:
    """FR-22, NFR-4, AC-22: a full flow with canary values leaves none in logs or status output."""
    import io
    import logging

    from atalanta.apply.flow.machine import State, StateMachine
    from atalanta.apply.telemetry import ApplyCounters, format_status
    from atalanta.config.logging import ROOT_LOGGER, configure_logging

    engine = _engine(tmp_path, "canary.db")
    with engine.begin() as conn:
        conn.execute(
            applications.update().values(employer=CANARIES[2], notes=CANARIES[0], job_id="job-1")
        )
    stream = io.StringIO()
    configure_logging("DEBUG", stream)
    try:
        machine = StateMachine(engine, clock=lambda: NOW)
        counters = ApplyCounters()
        log = _log(engine)
        for target in (State.AWAITING_APPROVAL, State.APPROVED, State.OPENING, State.FILLING):
            machine.transition(APP, target, detail={"email": CANARIES[0], "answer": CANARIES[2]})
        log.append(APP, "field_filled", meta={"field_id": "email"}, values={"email": CANARIES[0]})
        counters.field(status="ready")
        counters.field(status="refused")
        counters.refusal()
        counters.captcha_stop()
        counters.cap_hit("daily_cap")
        text = stream.getvalue() + format_status(APP, State.FILLING, counters)
    finally:
        logging.getLogger(ROOT_LOGGER).handlers.clear()
    assert "transition" in text
    for canary in CANARIES:
        assert canary not in text
    assert counters.snapshot() == {
        "fields.ready": 1,
        "fields.refused": 1,
        "refusals": 1,
        "captcha_stops": 1,
        "cap_hits.daily_cap": 1,
    }


def test_log_fields_reject_free_text() -> None:
    """NFR-4: only whitelisted keys with token-shaped values can reach a structured log."""
    from atalanta.apply.telemetry import safe_log_fields

    assert safe_log_fields(application_id="app-1", to_state="filling") == {
        "application_id": "app-1",
        "to_state": "filling",
    }
    with pytest.raises(ValueError, match="field"):
        safe_log_fields(email="x")
    with pytest.raises(ValueError, match="value"):
        safe_log_fields(application_id="jane.doe@example.org")
