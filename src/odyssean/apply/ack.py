"""Responsible-use notice and the `features.assisted_apply` gate (FR-26).

Every `apply` command goes through `gate_apply_command`: the feature flag first ("feature
disabled", exit 3), then the versioned acknowledgement stored in the apply store. A
non-interactive command never acknowledges by itself: it is refused with exit 3 until the user
accepts the notice with `odyssean apply ack` or the UI's notice page (SPEC-006 FR-2).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine, insert, select

from odyssean.apply.store.tables import ack

NOTICE_VERSION: Final = "1"
FEATURE_DISABLED_MESSAGE: Final = "feature disabled: set features.assisted_apply to enable apply"
EXIT_POLICY_REFUSAL: Final = 3
NOTICE_TEXT: Final = (
    "Responsible use of assisted apply\n"
    "- Assisted and human-approved: you review every value, and you press Submit yourself.\n"
    "- Low-volume: a daily cap and a per-employer cooldown apply, and cannot be raised "
    "from the command line.\n"
    "- Not for LinkedIn or Indeed: no automation runs against them.\n"
    "- You are responsible for what you submit and for following each site's terms."
)


class ApplyRefusedError(RuntimeError):
    exit_code = EXIT_POLICY_REFUSAL


class NoticeNotAcknowledgedError(ApplyRefusedError):
    """The notice has not been accepted yet; the CLI or the UI can record it (SPEC-006 FR-2)."""


class AckStore:
    def __init__(
        self, engine: Engine, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._engine = engine
        self._clock = clock

    def is_acknowledged(self, version: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(select(ack.c.id).where(ack.c.notice_version == version)).first()
        return found is not None

    def acknowledge(self, version: str) -> None:
        if self.is_acknowledged(version):
            return
        with self._engine.begin() as conn:
            conn.execute(insert(ack).values(notice_version=version, acknowledged_at=self._clock()))


def gate_apply_command(
    *,
    enabled: bool,
    store: AckStore,
    interactive: bool,
    show: Callable[[str], None],
    confirm: Callable[[], bool],
) -> None:
    """Raise `ApplyRefusedError` unless the feature is on and the notice is acknowledged."""
    if not enabled:
        raise ApplyRefusedError(FEATURE_DISABLED_MESSAGE)
    if store.is_acknowledged(NOTICE_VERSION):
        return
    if not interactive:
        raise NoticeNotAcknowledgedError(
            "responsible-use notice not acknowledged; read and accept it with "
            "`odyssean apply ack` or on the Apply page of the UI"
        )
    show(NOTICE_TEXT)
    if not confirm():
        raise ApplyRefusedError("responsible-use notice declined; nothing was done")
    store.acknowledge(NOTICE_VERSION)
