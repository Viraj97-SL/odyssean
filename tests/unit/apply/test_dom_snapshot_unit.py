"""A27: the snapshot script is registered, guard-approved and its output validated (no browser)."""

from typing import Any

import pytest

from atalanta.apply.allowlist import Allowlist
from atalanta.apply.guard import Action, ActionDenied, ActionGuard
from atalanta.apply.schema.dom_snapshot import (
    SNAPSHOT_SCRIPT,
    SNAPSHOT_SCRIPT_ID,
    SnapshotError,
    clean_label,
    parse_snapshot,
    register_snapshot_script,
    take_snapshot,
)


def _guard() -> ActionGuard:
    return ActionGuard(Allowlist([], localhost_harness=True))


def _field(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "index": 0, "tag": "input", "type": "text", "name": "n", "id": "", "label": "Name *",
        "group_label": "", "section": "", "aria_label": "", "help": "", "placeholder": "",
        "value": "", "required": True, "disabled": False, "read_only": False, "multiple": False,
        "autocomplete": "", "accept": "", "max_length": None, "form_action": "submit",
        "reasons": [], "options": [],
    }  # fmt: skip
    return base | over


class _Page:
    def __init__(self, raw: object) -> None:
        self.raw, self.seen = raw, []  # type: object, list[str]

    def evaluate(self, expression: str) -> object:
        self.seen.append(expression)
        return self.raw


def test_script_passes_the_guard_as_a_registered_read_only_script() -> None:
    """The reviewed script clears ActionGuard's ban list and is recorded by hash."""
    guard = _guard()
    digest = register_snapshot_script(guard)
    assert len(digest) == 64
    assert guard.authorize(Action("read", script_id=SNAPSHOT_SCRIPT_ID)).allowed


def test_unregistered_script_is_refused_and_arbitrary_evaluate_denied() -> None:
    guard = _guard()
    page = _Page({"fields": [], "controls": [], "truncated": False})
    with pytest.raises(ActionDenied):
        take_snapshot(page, guard)
    assert page.seen == []  # nothing ran
    with pytest.raises(ActionDenied):
        guard.authorize(Action("evaluate"))


def test_take_snapshot_sends_exactly_the_fixed_script() -> None:
    guard = _guard()
    register_snapshot_script(guard)
    page = _Page({"fields": [_field()], "controls": [], "truncated": False})
    snapshot = take_snapshot(page, guard)
    assert page.seen == [SNAPSHOT_SCRIPT]
    assert snapshot.logical_fields()[0].label == "Name"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"fields": [], "controls": []},
        {"fields": [_field(unexpected=1)], "controls": [], "truncated": False},
        {"fields": [_field(label="x" * 301)], "controls": [], "truncated": False},
    ],
)
def test_malformed_output_is_an_error(raw: object) -> None:
    with pytest.raises(SnapshotError):
        parse_snapshot(raw)


def test_grouping_radios_and_checkboxes() -> None:
    radios = [
        _field(index=i, type="radio", name="rtw", label=lbl, group_label="Right to work? *")
        for i, lbl in enumerate(["Yes", "No"])
    ]
    boxes = [
        _field(index=2 + i, type="checkbox", name="a[]", label=lbl, group_label="Areas")
        for i, lbl in enumerate(["ML", "Data"])
    ]
    snap = parse_snapshot({"fields": radios + boxes, "controls": [], "truncated": False})
    rtw, areas = snap.logical_fields()
    assert (rtw.kind, rtw.label, rtw.options) == ("radio", "Right to work?", ("Yes", "No"))
    assert (areas.kind, areas.options) == ("checkbox_group", ("ML", "Data"))


def test_hidden_reasons_make_a_field_not_visible() -> None:
    snap = parse_snapshot(
        {"fields": [_field(reasons=["display_none"])], "controls": [], "truncated": False}
    )
    assert not snap.fields[0].visible
    assert not snap.logical_fields()[0].visible


def test_clean_label() -> None:
    assert clean_label("Email *") == "Email"
    assert clean_label("Why * us") == "Why * us"
