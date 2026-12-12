"""FR-10, FR-17, FR-20 (A25): strict apply models; ProposedAnswer is the LLM's only schema."""

import pytest
from pydantic import TypeAdapter, ValidationError

from odyssean.apply.models import (
    SCHEMA_VERSION,
    ApplicationPlan,
    Citation,
    FieldPlan,
    FormField,
    FormSchema,
    ProposedAnswer,
    SpanCitation,
    UserAssertedCitation,
    citation_ref,
)

CITATION = TypeAdapter(Citation)


def _field(**overrides: object) -> FormField:
    data: dict[str, object] = {"field_id": "first_name", "label": "First name", "kind": "text"}
    data.update(overrides)
    return FormField.model_validate(data)


def test_proposed_answer_is_only_llm_schema() -> None:
    """FR-17: exactly five keys; any extra key (a tool call, an action) is rejected."""
    assert set(ProposedAnswer.model_fields) == {
        "value",
        "citations",
        "confidence",
        "abstain",
        "reason",
    }
    ok = {"value": "x", "citations": [], "confidence": 0.5, "abstain": False, "reason": None}
    ProposedAnswer.model_validate(ok)
    with pytest.raises(ValidationError):
        ProposedAnswer.model_validate({**ok, "tool_call": "click"})


def test_proposed_answer_abstain_has_no_value_and_confidence_is_bounded() -> None:
    """FR-17: an abstaining answer carries no value; confidence stays within 0 to 1."""
    with pytest.raises(ValidationError):
        ProposedAnswer(value="text", citations=[], confidence=0.5, abstain=True, reason="no")
    with pytest.raises(ValidationError):
        ProposedAnswer(value=None, citations=[], confidence=1.5, abstain=False, reason=None)
    assert ProposedAnswer(value=None, citations=[], confidence=0.0, abstain=True, reason="no")


def test_citation_is_a_tagged_union() -> None:
    """FR-17: a citation is a profile field, a source span or a user-asserted fact."""
    span = CITATION.validate_python(
        {
            "kind": "source_span",
            "doc_id": "cv-1",
            "span": {"start": 3, "end": 9, "quote": "Python"},
        }
    )
    assert isinstance(span, SpanCitation)
    assert citation_ref(span) == "cv-1:3-9"
    assert isinstance(
        CITATION.validate_python({"kind": "user_asserted", "fact_id": "u1"}), UserAssertedCitation
    )
    with pytest.raises(ValidationError):
        CITATION.validate_python(
            {
                "kind": "source_span",
                "doc_id": "cv-1",
                "span": {"start": 9, "end": 3, "quote": "Python"},
            }
        )
    with pytest.raises(ValidationError):
        CITATION.validate_python({"kind": "web", "url": "https://example.com"})


def test_every_model_forbids_extra_fields_and_carries_schema_version() -> None:
    """Section 8.2: `extra=forbid` everywhere, schema_version on the persisted models."""
    with pytest.raises(ValidationError):
        _field(surprise=1)
    assert FormSchema(ats="greenhouse", fields=[_field()]).schema_version == SCHEMA_VERSION
    assert ApplicationPlan.model_fields["schema_version"].default == SCHEMA_VERSION


def test_form_schema_rejects_duplicate_field_ids() -> None:
    """FR-10: field ids identify fields in plans and the audit log, so they must be unique."""
    with pytest.raises(ValidationError, match="duplicate"):
        FormSchema(ats="lever", fields=[_field(), _field()])


def test_field_plan_status_invariants() -> None:
    """FR-18, FR-20: ready needs a value, refused and needs_user a reason, LLM values citations."""
    FieldPlan(field_id="a", status="ready", value="v", origin="profile", rule_id="r1")
    with pytest.raises(ValidationError):
        FieldPlan(field_id="a", status="ready", value=None, origin="profile")
    with pytest.raises(ValidationError):
        FieldPlan(field_id="a", status="refused", value=None, origin="profile")
    with pytest.raises(ValidationError):
        FieldPlan(field_id="a", status="ready", value="v", origin="llm_answer", citations=[])
    with pytest.raises(ValidationError):
        FieldPlan(field_id="a", status="needs_user", value="v", origin="profile", reason="x")


def test_application_plan_round_trips_and_rejects_bad_url() -> None:
    """Section 8.2: a plan serialises to JSON and back unchanged."""
    plan = ApplicationPlan(
        application_id="app-1",
        job_id="job-1",
        ats="ashby",
        apply_url="https://jobs.ashbyhq.com/org/1/application",
        fields=[FieldPlan(field_id="a", status="unmapped", value=None, origin="profile")],
        state="planned",
    )
    assert ApplicationPlan.model_validate_json(plan.model_dump_json()) == plan
    with pytest.raises(ValidationError):
        ApplicationPlan(
            application_id="a",
            job_id="j",
            ats="ashby",
            apply_url="not a url",
            fields=[],
            state="planned",
        )
