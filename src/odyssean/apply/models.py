"""Data models of assisted apply (SPEC-003 section 8.2).

Every model forbids extra keys and is frozen. `ProposedAnswer` is the only shape an LLM may
return (FR-17): five fields, no tool calls. `SourceSpan` and `UserFacts` come from SPEC-002
(C23), which is not on this branch; `SourceSpan` below is a minimal stand-in with the same role
(a character range in a source document) and `UserFacts` is a plain mapping of approved keys.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

SCHEMA_VERSION: Final = 1

FieldKind = Literal[
    "text",
    "email",
    "tel",
    "url",
    "textarea",
    "select",
    "multiselect",
    "checkbox",
    "radio",
    "file",
    "date",
    "other",
]
FieldStatus = Literal["ready", "needs_user", "refused", "unmapped"]
Origin = Literal["profile", "user_fact", "llm_answer", "user_input"]
AtsName = Literal["greenhouse", "lever", "ashby"]
FieldSource = Literal["api", "dom", "both"]

# Approved user-entered facts (FR-18): key to value. Never derived from the CV.
UserFacts = dict[str, str]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceSpan(_Strict):
    """A character range in a source document (stand-in for the SPEC-002 type)."""

    doc_id: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end < self.start:
            raise ValueError("end must not precede start")
        return self


class ProfileFieldCitation(_Strict):
    kind: Literal["profile_field"] = "profile_field"
    field_id: str = Field(min_length=1)


class SpanCitation(_Strict):
    kind: Literal["source_span"] = "source_span"
    doc_id: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        SourceSpan(doc_id=self.doc_id, start=self.start, end=self.end)
        return self


class UserAssertedCitation(_Strict):
    kind: Literal["user_asserted"] = "user_asserted"
    fact_id: str = Field(min_length=1)


Citation = Annotated[
    ProfileFieldCitation | SpanCitation | UserAssertedCitation, Field(discriminator="kind")
]


def citation_ref(citation: Citation) -> str:
    """The id a citation points at (a context snippet id, a span `doc:start-end`, or a fact id)."""
    if isinstance(citation, ProfileFieldCitation):
        return citation.field_id
    if isinstance(citation, SpanCitation):
        return f"{citation.doc_id}:{citation.start}-{citation.end}"
    return citation.fact_id


class FormField(_Strict):
    field_id: str = Field(min_length=1)
    label: str
    kind: FieldKind
    required: bool = False
    options: list[str] = Field(default_factory=list)
    section: str | None = None
    visible: bool = True
    source: FieldSource = "dom"
    flags: list[str] = Field(default_factory=list)  # schema_mismatch, honeypot, sensitive


class FormSchema(_Strict):
    schema_version: int = SCHEMA_VERSION
    ats: AtsName
    fields: list[FormField]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        ids = [f.field_id for f in self.fields]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate field_id in form schema")
        return self


class FieldPlan(_Strict):
    field_id: str = Field(min_length=1)
    status: FieldStatus
    value: str | list[str] | None = None
    origin: Origin
    rule_id: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    citations: list[Citation] = Field(default_factory=list)
    reason: str | None = None

    @model_validator(mode="after")
    def _status_invariants(self) -> Self:
        if self.status == "ready" and self.value is None:
            raise ValueError("a ready field needs a value")
        if self.status != "ready" and self.value is not None:
            raise ValueError("only a ready field carries a value")
        if self.status in {"refused", "needs_user"} and not self.reason:
            raise ValueError(f"a {self.status} field needs a reason")
        if self.origin == "llm_answer" and self.status == "ready" and not self.citations:
            raise ValueError("an llm_answer value needs at least one citation")
        return self


class ProposedAnswer(_Strict):
    """The ONLY schema the LLM may return (FR-17)."""

    value: str | None
    citations: list[Citation]
    confidence: float = Field(ge=0.0, le=1.0)
    abstain: bool
    reason: str | None = None

    @model_validator(mode="after")
    def _abstain_has_no_value(self) -> Self:
        if self.abstain and self.value is not None:
            raise ValueError("an abstaining answer carries no value")
        return self


class ApplicationPlan(_Strict):
    schema_version: int = SCHEMA_VERSION
    application_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    ats: AtsName
    apply_url: HttpUrl
    fields: list[FieldPlan]
    approved_set_hash: str | None = None
    state: str
