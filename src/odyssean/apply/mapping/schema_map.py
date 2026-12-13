"""Map a whole `FormSchema` to profile keys (FR-11): the one place a form becomes `FieldEvidence`.

Used by the preconditions (which keys will this form need?) and the plan builder (which value
goes where?). Page text only ever selects a key; it never supplies a value.
"""

from __future__ import annotations

from odyssean.apply.mapping.rules import FieldEvidence, MappedField, map_fields
from odyssean.apply.models import FormField, FormSchema


def evidence_for(field: FormField) -> FieldEvidence:
    """The rule evidence for one schema field (its id doubles as the control name)."""
    return FieldEvidence(
        field_id=field.field_id, label=field.label, name=field.field_id, kind=field.kind
    )


def map_schema(schema: FormSchema) -> dict[str, MappedField]:
    """Global one-to-one mapping of every field in the schema (ties stay unmapped)."""
    return map_fields([evidence_for(f) for f in schema.fields])
