"""Plan-side models from SPEC-003 section 8.2 that the answer and review code share.

Only `Citation`, `FieldPlan` and `ProposedAnswer` live here for now (A44, A46, A51). A25 owns this
module and extends it with `FormField` and `ApplicationPlan`; keep these three field-for-field.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CitationKind = Literal["profile_field", "source_span", "user_asserted"]
FieldStatus = Literal["ready", "needs_user", "refused", "unmapped"]
FieldOrigin = Literal["profile", "user_fact", "llm_answer", "user_input"]


class Citation(BaseModel):
    """A pointer to the profile content an answer rests on; `quote` is filled once resolved."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: CitationKind
    ref: str = Field(min_length=1)
    quote: str | None = None


class ProposedAnswer(BaseModel):
    """The ONLY schema an LLM may return for a form field (FR-16, FR-17)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0, le=1)
    abstain: bool = False
    reason: str | None = None


class FieldPlan(BaseModel):
    """What the tool intends to do with one form field, and why (FR-20)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    field_id: str = Field(min_length=1)
    status: FieldStatus
    value: str | list[str] | None = None
    origin: FieldOrigin
    rule_id: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    citations: list[Citation] = Field(default_factory=list)
    reason: str | None = None
