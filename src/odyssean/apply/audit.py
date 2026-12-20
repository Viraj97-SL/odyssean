"""Append-only, hash-chained audit log (FR-22; T-11, T-46).

One chain covers the whole store: each record's hash covers its own content and the previous
record's hash, so editing or deleting any record breaks the chain from there on and `verify`
names the first record that no longer matches. Values are stored as hashes unless the config
opts in to plain values. Nothing here logs, and nothing writes values to structured logs.

Known limit: truncating the tail of the log (removing the newest records) leaves a valid chain.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine, insert, select

from odyssean.apply.store.tables import audit_log

GENESIS_HASH: Final = "0" * 64
OWNER_ONLY_MODE: Final = 0o600

EVENT_TYPES: Final[tuple[str, ...]] = (
    "plan_created",
    "approval",
    "browser_opened",
    "field_filled",
    "refusal",
    "flag",
    "captcha_stop",
    "user_event",
    "confirmation_evidence",
    "final_status",
    "cap_change",
    "config_change",
    "orchestrator_decision",  # SPEC-006 FR-19: what a tier reported and what was decided
)


def value_hash(value: str) -> str:
    """The stored stand-in for a value: SHA-256 hex of its UTF-8 bytes."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def restrict_to_owner(path: Path) -> None:
    """Best effort owner-only permissions (0600). Windows only honours the read-only bit."""
    if not path.exists():
        return
    os.chmod(path, OWNER_ONLY_MODE)


@dataclass(frozen=True)
class AuditRecord:
    seq: int
    application_id: str | None
    event_type: str
    payload: dict[str, Any]
    prev_hash: str
    hash: str
    at: datetime


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    checked: int
    first_bad_seq: int | None = None
    reason: str | None = None


def _record_hash(
    application_id: str | None,
    event_type: str,
    payload: Mapping[str, Any],
    prev_hash: str,
    at: datetime,
) -> str:
    canonical = json.dumps(
        [application_id, event_type, payload, prev_hash, at.astimezone(UTC).isoformat()],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(
        self,
        engine: Engine,
        *,
        store_plain_values: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._plain = store_plain_values
        self._clock = clock

    def append(
        self,
        application_id: str | None,
        event_type: str,
        *,
        meta: Mapping[str, Any] | None = None,
        values: Mapping[str, str] | None = None,
    ) -> AuditRecord:
        """Add one record. `meta` is stored as given (ids, counts); `values` are hashed."""
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown audit event type: {event_type!r}")
        stored = {k: (v if self._plain else value_hash(v)) for k, v in (values or {}).items()}
        payload: dict[str, Any] = {"meta": dict(meta or {}), "values": stored}
        at = self._clock()
        with self._engine.begin() as conn:
            prev = conn.execute(
                select(audit_log.c.hash).order_by(audit_log.c.seq.desc()).limit(1)
            ).scalar_one_or_none()
            prev_hash = prev or GENESIS_HASH
            digest = _record_hash(application_id, event_type, payload, prev_hash, at)
            result = conn.execute(
                insert(audit_log).values(
                    application_id=application_id,
                    event_type=event_type,
                    payload=payload,
                    prev_hash=prev_hash,
                    hash=digest,
                    at=at,
                )
            )
            key = result.inserted_primary_key
            if key is None:
                raise RuntimeError("audit insert returned no sequence number")
            seq = key[0]
        return AuditRecord(int(seq), application_id, event_type, payload, prev_hash, digest, at)

    def records(self, application_id: str | None = None) -> list[AuditRecord]:
        query = select(audit_log).order_by(audit_log.c.seq)
        if application_id is not None:
            query = query.where(audit_log.c.application_id == application_id)
        with self._engine.connect() as conn:
            rows = conn.execute(query).all()
        return [
            AuditRecord(r.seq, r.application_id, r.event_type, r.payload, r.prev_hash, r.hash, r.at)
            for r in rows
        ]

    def verify(self) -> VerifyResult:
        """Walk the whole chain; report the first record whose link or hash does not hold."""
        expected_prev = GENESIS_HASH
        records = self.records()
        for rec in records:
            if rec.prev_hash != expected_prev:
                return VerifyResult(False, len(records), rec.seq, "broken link to previous record")
            digest = _record_hash(
                rec.application_id, rec.event_type, rec.payload, rec.prev_hash, rec.at
            )
            if digest != rec.hash:
                return VerifyResult(False, len(records), rec.seq, "record content was altered")
            expected_prev = rec.hash
        return VerifyResult(True, len(records))
