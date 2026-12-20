"""Plan builder: `apply plan` as a service function (FR-2, FR-14, FR-20; AC-2).

Pipeline: load the form schema, run the preconditions (A49), map fields to profile keys (A31),
apply the refusal and sensitive-category rules (A28, A32), draft and verify free-text answers
under the per-form caps (A45 to A47), and render the review pack (A51). The result is an
`ApplicationPlan` in `awaiting_approval`; nothing here opens a browser, types into a page or sends
anything but read-only requests, so a plan is always a dry run. The schema comes from an injected
loader (the public Greenhouse API, or a snapshot taken earlier), never from a browser launched
here. Free-text fields are the only ones that can reach a model, and only when it is enabled.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import Engine

from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.answers.caps import FormLLMCaps, draft_form
from odyssean.apply.answers.context import AnswerContext, build_answer_context
from odyssean.apply.answers.draft import AnswerLLM
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.mapping.rules import FILE_COVER_LETTER, FILE_CV, MappedField
from odyssean.apply.mapping.schema_map import map_schema
from odyssean.apply.mapping.sensitive import plan_sensitive_field
from odyssean.apply.models import ApplicationPlan, FieldPlan, FormField, FormSchema
from odyssean.apply.plan_store import save_plan
from odyssean.apply.preconditions import (
    Blocker,
    PostingFetcher,
    PreconditionInputs,
    check_preconditions,
)
from odyssean.apply.profile_keys import flatten_profile
from odyssean.apply.review_pack import render_json, render_text
from odyssean.apply.schema.greenhouse_api import JobClosed
from odyssean.apply.schema.refusal import FieldFacts, sensitive_category
from odyssean.apply.settings import ApplySettings
from odyssean.profile.models import CandidateProfile, ScoringView

SchemaLoader = Callable[[], Awaitable[FormSchema]]
# SPEC-006 FR-7: given the fields the rules left open and the profile KEYS no rule used, a caller
# may choose a key per field id. It never sees or returns a value: values come from the profile.
UnmappedMapper = Callable[[Sequence[FormField], Sequence[str]], Awaitable[Mapping[str, str]]]
EXTRA_MAPPER_RULE: Final = "extra_mapper"
EXTRA_MAPPER_CONFIDENCE: Final = 0.5
FREE_TEXT_KINDS: Final = frozenset({"text", "textarea"})
_PROFILE_ORIGIN: Final = "profile"


@dataclass(frozen=True)
class PlanRequest:
    """Everything `plan_application` needs; collaborators are injected so tests need no network."""

    job_id: str
    employer: str
    apply_url: str
    adapter: AtsAdapter
    profile: CandidateProfile
    view: ScoringView  # the redacted view (FR-26): the only profile text a model may see
    load_schema: SchemaLoader
    fetch_posting: PostingFetcher
    engine: Engine
    audit: AuditLog
    settings: ApplySettings
    llm: AnswerLLM
    cluster_job_ids: Collection[str] = ()
    job_excerpt: str = ""
    override_duplicate: bool = False
    cv_file_label: str | None = None  # shown for the CV upload field; None means no stored CV
    source_channel: str = "direct"
    new_id: Callable[[], str] = lambda: uuid.uuid4().hex
    map_unmapped: UnmappedMapper | None = None  # None (the default) means rules only


@dataclass(frozen=True)
class PlanResult:
    """A built plan with its rendered review pack, or the blockers that stopped it."""

    plan: ApplicationPlan | None
    blockers: tuple[Blocker, ...] = ()
    review_text: str = ""
    review_json: str = ""


def _refused(field: FormField, reason: str) -> FieldPlan:
    return FieldPlan(
        field_id=field.field_id, status="refused", origin=_PROFILE_ORIGIN, reason=reason
    )


def _refusal(field: FormField) -> FieldPlan | None:
    if "honeypot" in field.flags:
        return _refused(field, "honeypot")
    if not field.visible:
        return _refused(field, "hidden_field")
    category = sensitive_category(
        FieldFacts(label=field.label, name=field.field_id, input_type=field.kind)
    )
    return _refused(field, category) if category else None


def _file_plan(field: FormField, key: str, cv_file_label: str | None) -> FieldPlan:
    if key == FILE_CV and cv_file_label:
        return FieldPlan(
            field_id=field.field_id,
            status="ready",
            value=cv_file_label,
            origin=_PROFILE_ORIGIN,
            rule_id=key,
            confidence=1.0,
        )
    reason = "no CV file is stored" if key == FILE_CV else "no cover letter file was supplied"
    return FieldPlan(
        field_id=field.field_id,
        status="needs_user",
        origin="user_input",
        rule_id=key,
        reason=reason,
    )


def _choice(field: FormField, value: str) -> str | None:
    if not field.options:
        return value
    wanted = value.strip().casefold()
    return next((o for o in field.options if o.strip().casefold() == wanted), None)


def _mapped_plan(
    field: FormField, mapped: MappedField, values: Mapping[str, str], cv_file_label: str | None
) -> FieldPlan:
    key = mapped.key or ""
    if key in {FILE_CV, FILE_COVER_LETTER}:
        return _file_plan(field, key, cv_file_label)
    base = {"field_id": field.field_id, "origin": _PROFILE_ORIGIN, "rule_id": key}
    value = values.get(key)
    if value is None:
        return FieldPlan(**base, status="needs_user", reason=f"the profile has no value for {key}")
    chosen = _choice(field, value)
    if chosen is None:
        return FieldPlan(
            **base, status="needs_user", reason="the profile value is not one of the form's choices"
        )
    return FieldPlan(**base, status="ready", value=chosen, confidence=mapped.confidence)


def _classify(
    field: FormField,
    mapped: MappedField | None,
    request: PlanRequest,
    values: Mapping[str, str],
) -> FieldPlan | None:
    """The plan for a field settled without a model, or None when it is a free-text question."""
    if field.source == "api":
        return FieldPlan(
            field_id=field.field_id,
            status="unmapped",
            origin="user_input",
            reason="listed by the API but not on the page; answer it on the form",
        )
    settled = _refusal(field) or plan_sensitive_field(field, request.profile.user_facts)
    if settled is not None:
        return settled
    if mapped is not None and mapped.key is not None:
        return _mapped_plan(field, mapped, values, request.cv_file_label)
    if field.kind in FREE_TEXT_KINDS:
        return None
    return FieldPlan(
        field_id=field.field_id,
        status="unmapped",
        origin="user_input",
        reason=(mapped.reason if mapped else None),
    )


def _is_open(field: FormField, plan: FieldPlan | None) -> bool:
    """True when the rules settled nothing for an on-page field (refusals are settled)."""
    return field.source != "api" and (plan is None or plan.status == "unmapped")


async def _extra_plans(
    schema: FormSchema,
    request: PlanRequest,
    values: Mapping[str, str],
    settled: Mapping[str, FieldPlan | None],
    used: Collection[str],
) -> dict[str, FieldPlan]:
    """Plans for open fields the caller's mapper could place (SPEC-006 FR-7).

    Refused and sensitive fields are settled before this and are never offered. An answer naming
    an unknown field, a key that was not offered, or a key two fields claim is dropped.
    """
    mapper = request.map_unmapped
    open_fields = [f for f in schema.fields if _is_open(f, settled[f.field_id])]
    free = sorted(key for key in values if key not in used)
    if mapper is None or not open_fields or not free:
        return {}
    chosen = await mapper(open_fields, free)
    claims = [chosen.get(f.field_id) for f in open_fields]
    plans: dict[str, FieldPlan] = {}
    for field, key in zip(open_fields, claims, strict=True):
        if key is None or key not in free or claims.count(key) > 1:
            continue
        mapped = MappedField(field.field_id, key, EXTRA_MAPPER_CONFIDENCE, EXTRA_MAPPER_RULE)
        plans[field.field_id] = _mapped_plan(field, mapped, values, request.cv_file_label)
    return plans


async def _plans_for(
    schema: FormSchema, request: PlanRequest, context: AnswerContext
) -> list[FieldPlan]:
    mapping = map_schema(schema)
    values = flatten_profile(request.profile)
    settled = {
        f.field_id: _classify(f, mapping.get(f.field_id), request, values) for f in schema.fields
    }
    if request.map_unmapped is not None:
        used = {m.key for m in mapping.values() if m.key}
        settled = {**settled, **await _extra_plans(schema, request, values, settled, used)}
    pending = [f for f in schema.fields if settled[f.field_id] is None]
    caps = FormLLMCaps.from_settings(request.settings.llm)
    drafted = {p.field_id: p for p in await draft_form(request.llm, pending, context, caps)}
    return [settled[f.field_id] or drafted[f.field_id] for f in schema.fields]


def _unmapped_blocker(
    schema: FormSchema, plans: list[FieldPlan], threshold: float
) -> Blocker | None:
    """FR-14: too many required, on-page fields with no mapping means an unsupported form."""
    status = {p.field_id: p.status for p in plans}
    required = [f for f in schema.fields if f.required and f.visible and f.source != "api"]
    unmapped = [f for f in required if status[f.field_id] == "unmapped"]
    if not required or len(unmapped) / len(required) <= threshold:
        return None
    return Blocker(
        "unsupported_form",
        f"{len(unmapped)} of {len(required)} required fields could not be mapped; "
        "apply by hand using the link",
    )


def _register(request: PlanRequest, ats: str) -> str:
    application_id = request.new_id()
    flow = HandWrittenFlow(request.engine, request.audit)
    flow.start(
        NewApplication(
            application_id, request.job_id, request.employer, request.source_channel, ats
        )
    )
    flow.request_approval(application_id)
    return application_id


async def _load(request: PlanRequest) -> FormSchema | Blocker:
    try:
        return await request.load_schema()
    except JobClosed:
        return Blocker("posting_closed", "the posting is closed; nothing to apply to")
    except (OSError, ValueError, RuntimeError) as error:
        return Blocker(
            "schema_unavailable", f"could not read the form ({type(error).__name__}); try again"
        )


async def plan_application(request: PlanRequest) -> PlanResult:
    """Build the plan and review pack. Never opens a browser; blockers return no plan."""
    schema = await _load(request)
    if isinstance(schema, Blocker):
        return PlanResult(None, (schema,))
    checked = await check_preconditions(
        PreconditionInputs(
            job_id=request.job_id,
            apply_url=request.apply_url,
            schema=schema,
            profile=request.profile,
            fetch_posting=request.fetch_posting,
            cluster_job_ids=request.cluster_job_ids,
            engine=request.engine,
            audit=request.audit,
            override_duplicate=request.override_duplicate,
        )
    )
    if not checked.ok:
        return PlanResult(None, checked.blockers)
    context = build_answer_context(request.view, request.job_excerpt)
    plans = await _plans_for(schema, request, context)
    unsupported = _unmapped_blocker(schema, plans, request.settings.unmapped_threshold)
    if unsupported is not None:
        return PlanResult(None, (unsupported,))
    application_id = _register(request, request.adapter.name)
    plan = ApplicationPlan(
        application_id=application_id,
        job_id=request.job_id,
        ats=request.adapter.name,
        apply_url=request.apply_url,
        fields=plans,
        state="awaiting_approval",
    )
    save_plan(request.engine, plan)
    labels = {f.field_id: f.label for f in schema.fields}
    excerpts = {s.snippet_id: s.text for s in context.snippets}
    return PlanResult(
        plan, (), render_text(plans, labels, excerpts), render_json(plans, labels, excerpts)
    )
