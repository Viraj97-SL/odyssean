"""FR-12, FR-15 (A39): snapshot facts feed the refusal classifier; read-back compares loosely."""

import pytest

from odyssean.apply.fill.engine import normalise_for_compare, selector_for
from odyssean.apply.fill.facts import facts_from_snapshot
from odyssean.apply.schema.dom_snapshot import SnapshotField
from odyssean.apply.schema.refusal import classify_field


def _field(**kw: object) -> SnapshotField:
    base: dict[str, object] = {
        "index": 0, "tag": "input", "type": "text", "name": "x", "id": "x", "label": "Full name",
        "group_label": "", "section": "", "aria_label": "", "help": "", "placeholder": "",
        "value": "", "required": False, "disabled": False, "read_only": False, "multiple": False,
        "autocomplete": "", "accept": "", "max_length": None, "form_action": None,
        "reasons": [], "options": [],
    }  # fmt: skip
    base.update(kw)
    return SnapshotField.model_validate(base)


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"reasons": ["display_none"]}, "honeypot_css_hidden"),
        ({"reasons": ["hidden_attribute"]}, "honeypot_hidden_attr"),
        ({"reasons": ["aria_hidden"]}, "honeypot_aria_hidden"),
        ({"reasons": ["off_screen"]}, "honeypot_offscreen"),
        ({"reasons": ["zero_size"]}, "honeypot_zero_size"),
        ({"tab_index": -1, "label": ""}, "honeypot_tabindex_unlabelled"),
        ({"type": "password"}, "credentials"),
        ({"label": "Card number"}, "payment"),
    ],
)
def test_snapshot_facts_drive_refusal(kw: dict[str, object], reason: str) -> None:
    refusal = classify_field(facts_from_snapshot(_field(**kw)))
    assert refusal is not None
    assert refusal.reason == reason


def test_ordinary_field_is_not_refused() -> None:
    assert classify_field(facts_from_snapshot(_field())) is None


def test_compare_normalisation() -> None:
    assert normalise_for_compare("SW1A 1AA", "text") == normalise_for_compare("sw1a1aa", "text")
    assert normalise_for_compare("(07700) 900-123", "tel") == normalise_for_compare(
        "07700900123", "tel"
    )
    assert normalise_for_compare("+447700900123", "tel") != normalise_for_compare(
        "07700900123", "tel"
    )


def test_selector_cannot_be_escaped_by_a_hostile_name() -> None:
    assert selector_for('a"] , [x') == '[name="a\\"] , [x"]'
