"""Build `FieldFacts` (A28) from a DOM snapshot field, so refusal is decided before any touch."""

from __future__ import annotations

from typing import Final

from odyssean.apply.schema.dom_snapshot import SnapshotField
from odyssean.apply.schema.refusal import FieldFacts

_CSS_HIDDEN: Final = frozenset({"display_none", "visibility_hidden", "opacity_zero"})


def facts_from_snapshot(field: SnapshotField) -> FieldFacts:
    """The page-reported facts for one field; every flag comes from the fixed read-only script."""
    reasons = set(field.reasons)
    return FieldFacts(
        label=field.label,
        name=field.name,
        element_id=field.id,
        aria_label=field.aria_label,
        autocomplete=field.autocomplete,
        input_type=field.type,
        css_hidden=bool(reasons & _CSS_HIDDEN),
        hidden_attr="hidden_attribute" in reasons,
        aria_hidden="aria_hidden" in reasons,
        off_screen="off_screen" in reasons,
        zero_size="zero_size" in reasons,
        tabindex=field.tab_index,
        has_visible_label=bool(field.label or field.aria_label),
    )
