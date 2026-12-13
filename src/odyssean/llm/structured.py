"""Schema-validated model output (FR-28): free text, extra fields and bad types are rejected.

A model answer is data, not code. The first JSON object in the text is parsed and validated
against a pydantic model with `extra="forbid"`; anything else raises `StructuredOutputError`,
and the caller falls back to its deterministic result. Nothing is repaired.
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ValidationError


class StructuredOutputError(ValueError):
    """The answer is not one JSON object matching the schema (message carries no answer text)."""


def parse_structured[M: BaseModel](text: str, schema: type[M]) -> M:
    """Validate the first JSON object in `text` against `schema`."""
    start = text.find("{")
    if start < 0:
        raise StructuredOutputError("no JSON object in the answer")
    try:
        raw, _ = json.JSONDecoder().raw_decode(text[start:])
        return schema.model_validate(raw)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise StructuredOutputError("answer does not match the output schema") from exc
