"""Merge the API-side and DOM-side form schemas (FR-10, A29).

Greenhouse offers a public question list (A26) and the rendered page (A27). They are
cross-checked: fields are paired by name (the API name maps to `job_application[<name>]` in the
DOM) and then, for what is left, by an identical label that is unique on both sides. A paired
field is `both`; a disagreement on kind, required flag or options is flagged `schema_mismatch`
and the stricter requirement wins. A visible API field missing from the page and a DOM field the
API never listed are kept and flagged too, so the plan builder can stop on drift (FR-14) instead
of guessing. Lever and Ashby have no public schema API: their fields come from the DOM only.

Merged fields are identified by their DOM name (that is what the fill layer addresses); API-only
fields keep the API name.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Final

from atalanta.apply.models import AtsName, FieldKind, FormField, FormSchema
from atalanta.apply.schema.dom_snapshot import LogicalField
from atalanta.apply.schema.refusal import normalise_label

SCHEMA_MISMATCH: Final = "schema_mismatch"
_DOM_KINDS: Final[dict[str, FieldKind]] = {
    "number": "text",
    "checkbox_group": "multiselect",
    "password": "other",
    "hidden": "other",
}
_FAMILIES: Final[tuple[frozenset[str], ...]] = (
    frozenset({"text", "email", "tel", "url", "textarea", "date", "other"}),
    frozenset({"select", "radio"}),
    frozenset({"multiselect", "checkbox"}),
    frozenset({"file"}),
)

ApiToDom = Callable[[str], Sequence[str]]


def greenhouse_dom_names(api_name: str) -> tuple[str, ...]:
    """DOM names a Greenhouse API field may have (verify against recordings, assumption 2)."""
    return (f"job_application[{api_name}]", f"job_application[{api_name}][]", api_name)


def _strip(name: str) -> str:
    return name.removesuffix("[]")


def _kind_compatible(api_kind: str, dom_kind: str) -> bool:
    if api_kind == dom_kind:
        return True
    return any(api_kind in family and dom_kind in family for family in _FAMILIES)


def _unique_id(base: str, taken: set[str]) -> str:
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}~{n}", n + 1
    taken.add(candidate)
    return candidate


def _dom_field_id(dom: LogicalField, taken: set[str]) -> str:
    return _unique_id(dom.name or f"#{dom.element_indexes[0] if dom.element_indexes else 0}", taken)


def _from_dom(dom: LogicalField, field_id: str, *, flags: list[str]) -> FormField:
    return FormField(
        field_id=field_id,
        label=dom.label,
        kind=_DOM_KINDS.get(dom.kind, dom.kind),  # type: ignore[arg-type]
        required=dom.required,
        options=list(dom.options),
        visible=dom.visible,
        source="dom",
        flags=flags,
    )


def _merge_pair(api: FormField, dom: LogicalField, field_id: str) -> FormField:
    own = _from_dom(dom, field_id, flags=[])
    disagree = (
        not _kind_compatible(api.kind, own.kind)
        or api.required != own.required
        or (bool(api.options) and bool(own.options) and set(api.options) != set(own.options))
    )
    return own.model_copy(
        update={
            "label": own.label or api.label,
            "required": api.required or own.required,
            "options": own.options or api.options,
            "section": api.section,
            "source": "both",
            "flags": [SCHEMA_MISMATCH] if disagree else [],
        }
    )


def _pair_by_name(
    api_fields: Sequence[FormField], dom_fields: Sequence[LogicalField], api_to_dom: ApiToDom
) -> dict[int, int]:
    """API index to DOM index, one-to-one, by mapped name."""
    by_name: dict[str, int] = {}
    for i, dom in enumerate(dom_fields):
        by_name.setdefault(_strip(dom.name), i)
    pairs: dict[int, int] = {}
    for a, api in enumerate(api_fields):
        for candidate in api_to_dom(api.field_id):
            j = by_name.get(_strip(candidate))
            if j is not None and j not in pairs.values():
                pairs[a] = j
                break
    return pairs


def _pair_by_label(
    api_fields: Sequence[FormField], dom_fields: Sequence[LogicalField], used: dict[int, int]
) -> dict[int, int]:
    """Pair what is left when the label is identical and unique on both sides."""
    api_by: dict[str, list[int]] = defaultdict(list)
    dom_by: dict[str, list[int]] = defaultdict(list)
    for a, api in enumerate(api_fields):
        if a not in used:
            api_by[normalise_label(api.label)].append(a)
    for d, dom in enumerate(dom_fields):
        if d not in used.values():
            dom_by[normalise_label(dom.label)].append(d)
    pairs: dict[int, int] = {}
    for label, api_idx in api_by.items():
        dom_idx = dom_by.get(label, [])
        if label and len(api_idx) == 1 and len(dom_idx) == 1:
            pairs[api_idx[0]] = dom_idx[0]
    return pairs


def merge_schemas(
    ats: AtsName,
    dom_fields: Sequence[LogicalField],
    *,
    api: FormSchema | None = None,
    api_to_dom: ApiToDom = greenhouse_dom_names,
) -> FormSchema:
    """Build the form schema from the DOM, cross-checked against the API schema when given."""
    taken: set[str] = set()
    if api is None:
        fields = [_from_dom(d, _dom_field_id(d, taken), flags=[]) for d in dom_fields]
        return FormSchema(ats=ats, fields=fields)
    pairs = _pair_by_name(api.fields, dom_fields, api_to_dom)
    pairs.update(_pair_by_label(api.fields, dom_fields, pairs))
    dom_to_api = {d: a for a, d in pairs.items()}
    merged: list[FormField] = []
    for d, dom in enumerate(dom_fields):
        field_id = _dom_field_id(dom, taken)
        if d in dom_to_api:
            merged.append(_merge_pair(api.fields[dom_to_api[d]], dom, field_id))
        else:
            merged.append(_from_dom(dom, field_id, flags=[SCHEMA_MISMATCH]))
    for a, api_field in enumerate(api.fields):
        if a not in pairs:
            flags = [SCHEMA_MISMATCH] if api_field.visible else []
            field_id = _unique_id(api_field.field_id, taken)
            merged.append(api_field.model_copy(update={"field_id": field_id, "flags": flags}))
    return FormSchema(ats=ats, fields=merged)
