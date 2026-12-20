"""The two opt-in automatic modes (SPEC-006 section 3.1): the gate and its audit record.

`apply.approval_mode` and `apply.submit_mode` both default to `manual`, where nothing in this
module does anything. Setting either to `auto` is the choice of the person running the toolkit
for their own applications. Before an automatic mode acts, the responsible-use notice must have
been acknowledged, and the change is written to the audit log as a `config_change` the first
time it is seen (and again when it is switched back).
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import Engine

from odyssean.apply.ack import NOTICE_VERSION, AckStore, ApplyRefusedError
from odyssean.apply.audit import AuditLog
from odyssean.apply.settings import ApplySettings

MODE_NAMES: Final = ("approval_mode", "submit_mode")
MODES_SETTING: Final = "apply_modes"
MANUAL: Final = "manual"
AUTO: Final = "auto"
AUTO_ACTOR: Final = "auto"  # recorded as `who` on what an automatic mode did
NOTICE_REQUIRED_MESSAGE: Final = (
    "an automatic apply mode is set, but the responsible-use notice is not acknowledged; "
    "accept it with `odyssean apply ack` or on the Apply page of the UI"
)


class AutoModeRefusedError(ApplyRefusedError):
    """An automatic mode may not act yet (the notice is not acknowledged). Exit code 3."""


def mode_snapshot(settings: ApplySettings) -> dict[str, str]:
    return {name: str(getattr(settings, name)) for name in MODE_NAMES}


def any_auto(settings: ApplySettings) -> bool:
    return AUTO in mode_snapshot(settings).values()


def notice_acknowledged(engine: Engine) -> bool:
    return AckStore(engine).is_acknowledged(NOTICE_VERSION)


def record_mode_changes(audit: AuditLog, settings: ApplySettings) -> bool:
    """Write a `config_change` record if the modes differ from the last recorded ones.

    With nothing recorded the modes are taken to be manual, so default settings write nothing.
    """
    snapshot = mode_snapshot(settings)
    previous = dict.fromkeys(MODE_NAMES, MANUAL)
    for rec in audit.records():
        meta = rec.payload["meta"]
        if rec.event_type == "config_change" and meta.get("setting") == MODES_SETTING:
            previous = dict(meta["snapshot"])
    if previous == snapshot:
        return False
    changed = {
        name: [previous.get(name), value]
        for name, value in snapshot.items()
        if previous.get(name) != value
    }
    meta = {"setting": MODES_SETTING, "snapshot": snapshot, "changed": changed}
    audit.append(None, "config_change", meta=meta)
    return True


def require_auto_allowed(engine: Engine, audit: AuditLog, settings: ApplySettings) -> None:
    """The gate in front of every automatic action: notice first, then the audit record."""
    if not any_auto(settings):
        return
    if not notice_acknowledged(engine):
        raise AutoModeRefusedError(NOTICE_REQUIRED_MESSAGE)
    record_mode_changes(audit, settings)
