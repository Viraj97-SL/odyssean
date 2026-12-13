"""Text and date fill engine (A39, A40; FR-12, FR-15; AC-12, AC-15).

For each approved value: stop if a bot wall halted the page; leave unrecognised repeated blocks
alone; refuse honeypot and sensitive fields from snapshot facts BEFORE touching the element (no
focus, no read); keep any value the user already typed; get the `ActionGuard`'s approval for the
`fill_text` verb; pace; write with Playwright's `fill` (real text insertion, so the input and
change events fire and controlled React inputs accept it, unlike a plain `.value =` assignment);
blur so on-blur reformatting shows; read back and compare after normalisation. A difference is
`fill_mismatch`: it is flagged and the field is left for the user (the flow continues).

Choice fields are in `choice.py`, files in A41. The engine has no click, key press or script verb
of its own, so it cannot submit.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.base import (
    FillContext,
    FillOutcome,
    Page,
    group_by_name,
    selector_for,
)
from odyssean.apply.fill.blocks import BlockReport, recognise_blocks
from odyssean.apply.fill.botwall import BotWallMonitor
from odyssean.apply.fill.facts import facts_from_snapshot
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.guard import Action, ActionDenied, ActionGuard, ElementInfo
from odyssean.apply.schema.dom_snapshot import DomSnapshot, SnapshotField
from odyssean.apply.schema.refusal import classify_field

TEXT_TYPES: Final = frozenset({"text", "email", "tel", "url", "number", "search", "textarea"})
DATE_TYPES: Final = frozenset({"date", "month"})
_PHONE_PUNCTUATION: Final = re.compile(r"[\s().-]+")
_SPACE: Final = re.compile(r"\s+")

__all__ = [
    "DATE_TYPES",
    "TEXT_TYPES",
    "FillEngine",
    "FillItem",
    "FillOutcome",
    "normalise_for_compare",
    "read_values",
    "selector_for",
]


@dataclass(frozen=True)
class FillItem:
    """One approved value for the field whose DOM `name` is `dom_name`."""

    field_id: str
    dom_name: str
    value: str


def normalise_for_compare(value: str, input_type: str) -> str:
    """Normal form used only to compare intended and actual values (case, spacing, phone marks)."""
    text = _SPACE.sub("", unicodedata.normalize("NFKC", value).casefold())
    return _PHONE_PUNCTUATION.sub("", text) if input_type == "tel" else text


def read_values(page: Page, guard: ActionGuard, snapshot: DomSnapshot) -> dict[str, str]:
    """Current values of the text fields, by name, through guard-approved reads."""
    guard.authorize(Action("read"))
    values: dict[str, str] = {}
    for field in snapshot.fields:
        if field.type in TEXT_TYPES | DATE_TYPES and field.name and field.visible:
            locator = page.locator(selector_for(field.name))
            if locator.count() == 1:
                values[field.name] = locator.input_value()
    return values


class FillEngine:
    def __init__(
        self,
        page: Page,
        guard: ActionGuard,
        monitor: BotWallMonitor,
        *,
        flow: ApplyFlow | None = None,
        audit: AuditLog | None = None,
        application_id: str | None = None,
        pace: Callable[[], None] = lambda: None,
    ) -> None:
        self.context = FillContext(page, guard, monitor, flow, audit, application_id, pace)

    def fill_text(
        self,
        items: Sequence[FillItem],
        snapshot: DomSnapshot,
        *,
        kinds: frozenset[str] = TEXT_TYPES,
    ) -> list[FillOutcome]:
        """Fill each item in order. Raises `AutomationHalted` if a bot wall stopped the page."""
        by_name = group_by_name(snapshot)
        blocks = recognise_blocks(snapshot)
        outcomes = []
        for item in items:
            self.context.monitor.require_clear()
            outcome = self._fill_one(item, by_name.get(item.dom_name, []), blocks, kinds)
            outcomes.append(outcome)
            self.context.record(outcome)
        return outcomes

    def _fill_one(
        self,
        item: FillItem,
        matches: list[SnapshotField],
        blocks: BlockReport,
        kinds: frozenset[str],
    ) -> FillOutcome:
        if len(matches) != 1:
            reason = "not_found" if not matches else "ambiguous"
            return FillOutcome(item.field_id, "skipped", reason)
        field = matches[0]
        if not blocks.allows(item.dom_name):
            return FillOutcome(item.field_id, "skipped", "unrecognised_block")
        refusal = classify_field(facts_from_snapshot(field))
        if refusal is not None:  # decided from snapshot facts: the element is never touched
            return FillOutcome(item.field_id, "refused", refusal.reason)
        if field.type not in kinds:
            return FillOutcome(item.field_id, "skipped", "unsupported_kind")
        if field.disabled or field.read_only:
            return FillOutcome(item.field_id, "skipped", "not_editable")
        return self._write(item, field)

    def _write(self, item: FillItem, field: SnapshotField) -> FillOutcome:
        locator = self.context.page.locator(selector_for(item.dom_name))
        if locator.count() != 1:
            return FillOutcome(item.field_id, "skipped", "ambiguous")
        if locator.input_value().strip():
            return FillOutcome(item.field_id, "kept_user_value", "field_not_empty")
        element = ElementInfo(tag=field.tag, type=field.type, name=field.label, in_form=True)
        try:
            self.context.guard.authorize(Action("fill_text", element, value=item.value))
        except ActionDenied as denied:
            return FillOutcome(item.field_id, "denied", denied.decision.reason)
        self.context.pace()
        locator.fill(item.value)
        locator.blur()  # lets on-blur reformatting happen before the read-back
        actual = locator.input_value()
        same = normalise_for_compare(actual, field.type) == normalise_for_compare(
            item.value, field.type
        )
        return FillOutcome(item.field_id, "filled" if same else "fill_mismatch")
