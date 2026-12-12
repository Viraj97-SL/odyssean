"""Select, radio, checkbox-group and date filling (A40; FR-12; AC-12).

Options are matched on their visible label or value after case, space and Unicode folding, and
only when exactly one option matches; otherwise the field is left to the user. Nothing the user
already chose is changed (any checked member or selected value keeps the whole field). Each
choice goes through the `ActionGuard` verbs `select_option` and `check`: there is no click verb,
and an option whose name looks like a submit label is denied. Every write is read back.

Dates: `type=month` takes `YYYY-MM`; `type=date` needs a full date and a month-precision profile
value is ambiguous, so it is left to the user; a text box is filled only when its placeholder
names the format unambiguously.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.apply.fill.base import (
    FillContext,
    FillOutcome,
    Locator,
    group_by_name,
    selector_for,
)
from odyssean.apply.fill.blocks import recognise_blocks
from odyssean.apply.fill.engine import DATE_TYPES, TEXT_TYPES, FillEngine, FillItem
from odyssean.apply.fill.engine import normalise_for_compare as fold
from odyssean.apply.fill.facts import facts_from_snapshot
from odyssean.apply.guard import Action, ActionDenied, ElementInfo
from odyssean.apply.schema.dom_snapshot import DomSnapshot, SnapshotField
from odyssean.apply.schema.refusal import classify_field

_ISO: Final = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?$")
_PLACEHOLDER_FORMATS: Final = {
    "mm/yyyy": "{m}/{y}",
    "mm-yyyy": "{m}-{y}",
    "mm.yyyy": "{m}.{y}",
    "yyyy-mm": "{y}-{m}",
    "dd/mm/yyyy": "{d}/{m}/{y}",
    "dd-mm-yyyy": "{d}-{m}-{y}",
    "dd.mm.yyyy": "{d}.{m}.{y}",
    "mm/dd/yyyy": "{m}/{d}/{y}",
    "yyyy-mm-dd": "{y}-{m}-{d}",
}


@dataclass(frozen=True)
class ChoiceItem:
    """An approved choice: one label for a select or radio, labels for a checkbox group, or
    `True` to tick a single checkbox."""

    field_id: str
    dom_name: str
    value: str | tuple[str, ...] | bool


@dataclass(frozen=True)
class DateItem:
    field_id: str
    dom_name: str
    value: str  # `YYYY-MM` (month precision) or `YYYY-MM-DD`


def resolve_date(value: str, field: SnapshotField) -> str | None:
    """The text to type into this field for an ISO value, or None when it would be a guess."""
    match = _ISO.match(value)
    if match is None:
        return None
    year, month, day = match.groups()
    if field.type == "month":
        return f"{year}-{month}"
    if field.type == "date":
        return f"{year}-{month}-{day}" if day else None
    template = _PLACEHOLDER_FORMATS.get(field.placeholder.casefold().replace(" ", ""))
    if template is None or ("{d}" in template and not day):
        return None
    return template.format(y=year, m=month, d=day)


def _match_option(wanted: str, candidates: Sequence[tuple[str, str]]) -> int | None:
    """Index of the one candidate whose label or value equals `wanted` after folding."""
    target = fold(wanted, "text")
    hits = [
        i
        for i, (label, value) in enumerate(candidates)
        if target in {fold(label, "text"), fold(value, "text")}
    ]
    return hits[0] if len(hits) == 1 else None


class ChoiceFiller:
    def __init__(self, engine: FillEngine) -> None:
        self._engine = engine
        self._ctx: FillContext = engine.context

    def fill_dates(self, items: Sequence[DateItem], snapshot: DomSnapshot) -> list[FillOutcome]:
        by_name = group_by_name(snapshot)
        resolved: list[FillItem] = []
        outcomes: dict[str, FillOutcome] = {}
        for item in items:
            matches = by_name.get(item.dom_name, [])
            text = resolve_date(item.value, matches[0]) if len(matches) == 1 else None
            if text is None:
                reason = "ambiguous_date" if matches else "not_found"
                outcomes[item.field_id] = FillOutcome(item.field_id, "skipped", reason)
                self._ctx.record(outcomes[item.field_id])
            else:
                resolved.append(FillItem(item.field_id, item.dom_name, text))
        for done in self._engine.fill_text(resolved, snapshot, kinds=TEXT_TYPES | DATE_TYPES):
            outcomes[done.field_id] = done
        return [outcomes[i.field_id] for i in items]

    def fill_choices(self, items: Sequence[ChoiceItem], snapshot: DomSnapshot) -> list[FillOutcome]:
        by_name = group_by_name(snapshot)
        blocks = recognise_blocks(snapshot)
        outcomes = []
        for item in items:
            self._ctx.monitor.require_clear()
            members = by_name.get(item.dom_name, [])
            if not blocks.allows(item.dom_name):
                outcome = FillOutcome(item.field_id, "skipped", "unrecognised_block")
            else:
                outcome = self._fill_one(item, members)
            outcomes.append(outcome)
            self._ctx.record(outcome)
        return outcomes

    def _fill_one(self, item: ChoiceItem, members: list[SnapshotField]) -> FillOutcome:
        if not members:
            return FillOutcome(item.field_id, "skipped", "not_found")
        for member in members:
            refusal = classify_field(facts_from_snapshot(member))
            if refusal is not None:  # before any locator call: refused fields are never touched
                return FillOutcome(item.field_id, "refused", refusal.reason)
        if any(m.disabled for m in members):
            return FillOutcome(item.field_id, "skipped", "not_editable")
        locator = self._ctx.page.locator(selector_for(item.dom_name))
        if locator.count() != len(members):
            return FillOutcome(item.field_id, "skipped", "ambiguous")
        kind = members[0].type
        if kind == "select-one" and isinstance(item.value, str):
            return self._select(item, members[0], locator)
        if kind in {"radio", "checkbox"}:
            return self._tick(item, members, locator)
        return FillOutcome(item.field_id, "skipped", "unsupported_kind")

    def _select(self, item: ChoiceItem, field: SnapshotField, locator: Locator) -> FillOutcome:
        options = [(o.label, o.value) for o in field.options if o.value]
        index = _match_option(str(item.value), options)
        if index is None:
            return FillOutcome(item.field_id, "skipped", "no_matching_option")
        if locator.input_value():
            return FillOutcome(item.field_id, "kept_user_value", "field_not_empty")
        element = ElementInfo(tag="select", type=field.type, name=field.label, in_form=True)
        denied = self._denied(item, Action("select_option", element, value=options[index][0]))
        if denied is not None:
            return denied
        self._ctx.pace()
        locator.select_option(label=options[index][0])
        ok = locator.input_value() == options[index][1]
        return FillOutcome(item.field_id, "filled" if ok else "fill_mismatch")

    def _tick(
        self, item: ChoiceItem, members: list[SnapshotField], locator: Locator
    ) -> FillOutcome:
        wanted = self._wanted_indexes(item, members)
        if wanted is None:
            return FillOutcome(item.field_id, "skipped", "no_matching_option")
        if not wanted:
            return FillOutcome(item.field_id, "skipped", "not_requested")
        if any(locator.nth(i).is_checked() for i in range(len(members))):
            return FillOutcome(item.field_id, "kept_user_value", "already_chosen")
        for i in wanted:
            denied = self._denied(item, Action("check", _element(members[i]), value=None))
            if denied is not None:
                return denied
        for i in wanted:
            self._ctx.pace()
            locator.nth(i).check()
        ok = all(locator.nth(i).is_checked() for i in wanted)
        return FillOutcome(item.field_id, "filled" if ok else "fill_mismatch")

    @staticmethod
    def _wanted_indexes(item: ChoiceItem, members: list[SnapshotField]) -> list[int] | None:
        """Member indexes to tick: `[]` when nothing was asked for, None when a label is unknown."""
        candidates = [(m.label or m.value, m.value) for m in members]
        if isinstance(item.value, bool):
            return [0] if item.value and len(members) == 1 else ([] if not item.value else None)
        labels = (item.value,) if isinstance(item.value, str) else item.value
        if members[0].type == "radio" and len(labels) != 1:
            return None
        found = [_match_option(label, candidates) for label in labels]
        return None if None in found or not found else [i for i in found if i is not None]

    def _denied(self, item: ChoiceItem, action: Action) -> FillOutcome | None:
        try:
            self._ctx.guard.authorize(action)
        except ActionDenied as denied:
            return FillOutcome(item.field_id, "denied", denied.decision.reason)
        return None


def _element(member: SnapshotField) -> ElementInfo:
    return ElementInfo(
        tag="input", type=member.type, name=member.label or member.value, in_form=True
    )
