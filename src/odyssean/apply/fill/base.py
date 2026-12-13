"""Shared parts of the fill layer: outcomes, the page protocol and the per-page context.

`FillContext` bundles what every filler needs (the page, the `ActionGuard`, the bot-wall monitor,
persistence and pacing) and records outcomes: filled fields go to `ApplyFlow.record_filled` so a
crash never re-fills, and refusals and every other non-trivial result (a mismatch, or a field left
to the user and why) go to the audit log as flags. Outcomes carry ids, statuses and reason codes
only, never field values.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final, Literal, Protocol

from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.botwall import BotWallMonitor
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.guard import ActionGuard
from odyssean.apply.schema.dom_snapshot import DomSnapshot, SnapshotField

OutcomeStatus = Literal[
    "filled", "fill_mismatch", "refused", "kept_user_value", "skipped", "denied"
]
WRITTEN: Final = frozenset({"filled", "fill_mismatch"})
QUIET_REASONS: Final = frozenset({"not_requested"})


class Locator(Protocol):
    def count(self) -> int: ...
    def nth(self, index: int) -> Locator: ...
    def input_value(self) -> str: ...
    def is_checked(self) -> bool: ...
    def fill(self, value: str) -> None: ...
    def blur(self) -> None: ...
    def check(self) -> None: ...
    def select_option(self, *, label: str) -> list[str]: ...


class Page(Protocol):
    def locator(self, selector: str) -> Locator: ...


@dataclass(frozen=True)
class FillOutcome:
    field_id: str
    status: OutcomeStatus
    reason: str | None = None


def selector_for(name: str) -> str:
    """A CSS attribute selector for a `name`; the value is JSON-quoted so it cannot escape."""
    return f"[name={json.dumps(name)}]"


def group_by_name(snapshot: DomSnapshot) -> dict[str, list[SnapshotField]]:
    grouped: dict[str, list[SnapshotField]] = {}
    for item in snapshot.fields:
        if item.name:
            grouped.setdefault(item.name, []).append(item)
    return grouped


@dataclass
class FillContext:
    page: Page
    guard: ActionGuard
    monitor: BotWallMonitor
    flow: ApplyFlow | None = None
    audit: AuditLog | None = None
    application_id: str | None = None
    pace: Callable[[], None] = field(default=lambda: None)

    def record(self, outcome: FillOutcome) -> None:
        """Persist what happened: filled fields, and flags and refusals in the audit log."""
        app = self.application_id
        if app is None:
            return
        if outcome.status in WRITTEN and self.flow is not None:
            self.flow.record_filled(app, [outcome.field_id])
        if self.audit is None or outcome.status == "filled" or outcome.reason in QUIET_REASONS:
            return
        kind = "refusal" if outcome.status == "refused" else "flag"
        meta = {"field_id": outcome.field_id, "status": outcome.status, "reason": outcome.reason}
        self.audit.append(app, kind, meta=meta)
