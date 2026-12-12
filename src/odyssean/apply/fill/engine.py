"""Text fill engine (A39; FR-12, FR-15; AC-12, AC-15).

For each approved text value: stop if a bot wall halted the page; refuse honeypot and sensitive
fields from snapshot facts BEFORE touching the element (no focus, no read); keep any value the
user already typed; get the `ActionGuard`'s approval for the `fill_text` verb; pace; write with
Playwright's `fill` (real text insertion, so the input and change events fire and controlled
React inputs accept it, unlike a plain `.value =` assignment); blur so on-blur reformatting shows;
read back and compare after normalisation. A difference is `fill_mismatch`: it is flagged and the
field is left for the user (the flow continues). Values never go into outcomes or logs; the
outcome carries only ids, statuses and reason codes.

Choice fields, dates and files belong to A40 and A41. The engine has no click, key press or script
verb of its own, so it cannot submit.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol

from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.botwall import BotWallMonitor
from odyssean.apply.fill.facts import facts_from_snapshot
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.guard import Action, ActionDenied, ActionGuard, ElementInfo
from odyssean.apply.schema.dom_snapshot import DomSnapshot, SnapshotField
from odyssean.apply.schema.refusal import classify_field

TEXT_TYPES: Final = frozenset({"text", "email", "tel", "url", "number", "search", "textarea"})
_PHONE_PUNCTUATION: Final = re.compile(r"[\s().-]+")
_SPACE: Final = re.compile(r"\s+")

OutcomeStatus = Literal[
    "filled", "fill_mismatch", "refused", "kept_user_value", "skipped", "denied"
]


class _Locator(Protocol):
    def count(self) -> int: ...
    def input_value(self) -> str: ...
    def fill(self, value: str) -> None: ...
    def blur(self) -> None: ...


class _Page(Protocol):
    def locator(self, selector: str) -> _Locator: ...


@dataclass(frozen=True)
class FillItem:
    """One approved value for the field whose DOM `name` is `dom_name`."""

    field_id: str
    dom_name: str
    value: str


@dataclass(frozen=True)
class FillOutcome:
    field_id: str
    status: OutcomeStatus
    reason: str | None = None


def normalise_for_compare(value: str, input_type: str) -> str:
    """Normal form used only to compare intended and actual values (case, spacing, phone marks)."""
    text = _SPACE.sub("", unicodedata.normalize("NFKC", value).casefold())
    return _PHONE_PUNCTUATION.sub("", text) if input_type == "tel" else text


def selector_for(name: str) -> str:
    """A CSS attribute selector for a `name`; the value is JSON-quoted so it cannot escape."""
    return f"[name={json.dumps(name)}]"


def read_values(page: _Page, guard: ActionGuard, snapshot: DomSnapshot) -> dict[str, str]:
    """Current values of the text fields, by name, through guard-approved reads."""
    guard.authorize(Action("read"))
    values: dict[str, str] = {}
    for field in snapshot.fields:
        if field.type in TEXT_TYPES and field.name and field.visible:
            locator = page.locator(selector_for(field.name))
            if locator.count() == 1:
                values[field.name] = locator.input_value()
    return values


class FillEngine:
    def __init__(
        self,
        page: _Page,
        guard: ActionGuard,
        monitor: BotWallMonitor,
        *,
        flow: ApplyFlow | None = None,
        audit: AuditLog | None = None,
        application_id: str | None = None,
        pace: Callable[[], None] = lambda: None,
    ) -> None:
        self._page = page
        self._guard = guard
        self._monitor = monitor
        self._flow = flow
        self._audit = audit
        self._application_id = application_id
        self._pace = pace

    def fill_text(self, items: Sequence[FillItem], snapshot: DomSnapshot) -> list[FillOutcome]:
        """Fill each item in order. Raises `AutomationHalted` if a bot wall stopped the page."""
        by_name: Mapping[str, list[SnapshotField]] = _group_by_name(snapshot)
        outcomes = []
        for item in items:
            self._monitor.require_clear()
            outcome = self._fill_one(item, by_name.get(item.dom_name, []))
            outcomes.append(outcome)
            self._record(outcome)
        return outcomes

    def _record(self, outcome: FillOutcome) -> None:
        """Persist what happened: filled fields (so a crash never re-fills) and flags."""
        app = self._application_id
        if app is None:
            return
        if outcome.status in {"filled", "fill_mismatch"} and self._flow is not None:
            self._flow.record_filled(app, [outcome.field_id])
        if self._audit is None or outcome.status in {"filled", "skipped"}:
            return
        kind = "refusal" if outcome.status == "refused" else "flag"
        meta = {"field_id": outcome.field_id, "status": outcome.status, "reason": outcome.reason}
        self._audit.append(app, kind, meta=meta)

    def _fill_one(self, item: FillItem, matches: list[SnapshotField]) -> FillOutcome:
        if len(matches) != 1:
            return FillOutcome(
                item.field_id, "skipped", "not_found" if not matches else "ambiguous"
            )
        field = matches[0]
        refusal = classify_field(facts_from_snapshot(field))
        if refusal is not None:  # decided from snapshot facts: the element is never touched
            return FillOutcome(item.field_id, "refused", refusal.reason)
        if field.type not in TEXT_TYPES:
            return FillOutcome(item.field_id, "skipped", "unsupported_kind")
        if field.disabled or field.read_only:
            return FillOutcome(item.field_id, "skipped", "not_editable")
        return self._write(item, field)

    def _write(self, item: FillItem, field: SnapshotField) -> FillOutcome:
        locator = self._page.locator(selector_for(item.dom_name))
        if locator.count() != 1:
            return FillOutcome(item.field_id, "skipped", "ambiguous")
        if locator.input_value().strip():
            return FillOutcome(item.field_id, "kept_user_value", "field_not_empty")
        element = ElementInfo(tag=field.tag, type=field.type, name=field.label, in_form=True)
        try:
            self._guard.authorize(Action("fill_text", element, value=item.value))
        except ActionDenied as denied:
            return FillOutcome(item.field_id, "denied", denied.decision.reason)
        self._pace()
        locator.fill(item.value)
        locator.blur()  # lets on-blur reformatting happen before the read-back
        actual = locator.input_value()
        same = normalise_for_compare(actual, field.type) == normalise_for_compare(
            item.value, field.type
        )
        return FillOutcome(item.field_id, "filled" if same else "fill_mismatch")


def _group_by_name(snapshot: DomSnapshot) -> dict[str, list[SnapshotField]]:
    grouped: dict[str, list[SnapshotField]] = {}
    for field in snapshot.fields:
        if field.name:
            grouped.setdefault(field.name, []).append(field)
    return grouped
