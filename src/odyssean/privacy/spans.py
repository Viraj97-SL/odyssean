"""Detected-entity spans shared by every detector and the placeholder step (FR-8)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

EntityLabel = Literal[
    "person_name",
    "email",
    "phone",
    "postcode",
    "ni_number",
    "address",
    "url",
    "handle",
    "date_of_birth",
    "organisation",
    "referee_block",
]


class PiiSpan(BaseModel):
    """A detected entity: code-point offsets into the text it was found in, end exclusive."""

    model_config = ConfigDict(frozen=True)

    start: int = Field(ge=0)
    end: int = Field(ge=1)
    label: EntityLabel

    @model_validator(mode="after")
    def _ordered(self) -> PiiSpan:
        if self.end <= self.start:
            raise ValueError("end must be greater than start")
        return self


def merge_spans(spans: Iterable[PiiSpan]) -> list[PiiSpan]:
    """Union overlapping or touching spans; the longer span's label wins (over-redact, FR-8)."""
    merged: list[PiiSpan] = []
    for span in sorted(spans, key=lambda s: (s.start, -s.end)):
        if merged and span.start <= merged[-1].end:
            last = merged[-1]
            longer = span if (span.end - span.start) > (last.end - last.start) else last
            merged[-1] = PiiSpan(start=last.start, end=max(last.end, span.end), label=longer.label)
        else:
            merged.append(span)
    return merged
