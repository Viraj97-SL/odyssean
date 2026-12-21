"""Assisted apply as a service (A55; FR-2, FR-20, FR-23, FR-24, FR-26, FR-27).

The CLI (`odyssean apply ...`) and the review UI (A56) both call these functions, so the two can
never disagree about a rule. Nothing here submits an application: there is no submit function, no
click and no key press. The service wires the A49 to A54 building blocks to the world:

- the posting is re-fetched and the form schema is read through the injected `ApplyEnvironment`
  (`apply_env`); Lever and Ashby have no public schema API, so planning stops with the manual link;
- the job and its dedup cluster come from the SPEC-001 `job` table;
- free-text answers go through `GatedLLMClient` and a redacted `ScoringView`; with no provider,
  no key or a blocked redaction gate, drafting is skipped and those fields are `needs_user`,
  never a guess; a configured cloud adapter without consent is refused with exit code 3 (AC-16);
- opening checks the approval, then the in-flight, daily and per-employer caps, then paces
  navigations, then fills the approved values only.

SPEC-006 section 3.1 adds two opt-in modes, both `manual` by default, where the above holds
unchanged. With `apply.approval_mode = "auto"` a plan with nothing left for the user is approved
on planning (`flow.auto_approve`); with `apply.submit_mode = "auto"` the open session ends with
the one audited click of `flow.auto_submit`, which is the only code that presses Submit.
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, insert, select

from odyssean.apply.ack import (
    FEATURE_DISABLED_MESSAGE,
    NOTICE_VERSION,
    AckStore,
    ApplyRefusedError,
    gate_apply_command,
)
from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.allowlist import host_of
from odyssean.apply.answers.context import build_answer_context
from odyssean.apply.answers.draft import AnswerLLM
from odyssean.apply.approval import approve, edit_field, reject_field, verify_approval
from odyssean.apply.audit import AuditLog, AuditRecord, VerifyResult
from odyssean.apply.caps import CapGuard, HostPacer, record_cap_changes
from odyssean.apply.flow.auto_approve import AutoApproval, auto_approve
from odyssean.apply.flow.auto_submit import AutoSubmitRequest, AutoSubmitResult, auto_submit
from odyssean.apply.flow.confirm import ConfirmationObserver
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.modes import require_auto_allowed
from odyssean.apply.flow.watch import ConfirmationWatcher
from odyssean.apply.models import ApplicationPlan, FormSchema
from odyssean.apply.open import BrowserSession, CvFile, OpenRequest, OpenResult, open_and_fill
from odyssean.apply.plan import (
    PlanRequest,
    PlanResult,
    SchemaLoader,
    UnmappedMapper,
    plan_application,
)
from odyssean.apply.plan_store import PlanNotFoundError, load_plan
from odyssean.apply.preconditions import Blocker
from odyssean.apply.review_pack import render_text, row_dict
from odyssean.apply.settings import ApplySettings, load_apply_settings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import application_events, applications
from odyssean.apply.tracking import (
    ApplicationRow,
    Funnel,
    StatusChange,
    abandon,
    export_csv,
    funnel,
    list_applications,
    mark_submitted,
    record_outcome,
    status_history,
)
from odyssean.config.settings import Settings
from odyssean.cv.profile_store import load_profile
from odyssean.domain.errors import OdysseanError, ProfileNotFound
from odyssean.llm.protocol import LLMDisabledError, LLMError, LLMResponse
from odyssean.privacy.consent import ConsentRefusedError, ConsentText
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.llm import GateContext, build_gated_llm
from odyssean.privacy.name_model import installed_redactor
from odyssean.profile.models import CandidateProfile, ScoringView
from odyssean.profile.scoring_view import build_scoring_view
from odyssean.services.apply_env import ApplyEnvironment
from odyssean.services.apply_jobs import JobSummary, lookup_job
from odyssean.services.llm import LLMAccess, require_consent
from odyssean.services.store import NO_CV_MESSAGE, resolve_cv_id
from odyssean.storage.cv_tables import cv_file

EXIT_POLICY_REFUSAL: Final = 3
LABELS_EVENT: Final = "plan_labels"
DUPLICATE_CODE: Final = "duplicate_application"
CV_UPLOAD_LABEL: Final = "CV.pdf"
STAGING_DIRNAME: Final = "apply_staging"
NEXT_STEP: Final[Mapping[str, str]] = {
    State.PLANNED.value: "request approval",
    State.AWAITING_APPROVAL.value: "review the plan, then `apply approve`",
    State.APPROVED.value: "`apply open --fill` to open and pre-fill the form",
    State.OPENING.value: "the browser is starting; `apply open --fill` resumes after a crash",
    State.FILLING.value: "the form is being filled; `apply open --fill` resumes after a crash",
    State.FILLED_AWAITING_USER.value: (
        "review the form in the browser and submit it yourself, then `apply mark-submitted`"
    ),
    State.BLOCKED_CAPTCHA.value: "solve the challenge yourself in the browser; nothing is retried",
    State.SUBMIT_UNCONFIRMED.value: "`apply mark-submitted` if you did submit it",
    State.CONFIRMED.value: "done; record the result with `apply outcome`",
    State.USER_ATTESTED.value: "done; record the result with `apply outcome`",
    State.ABANDONED.value: "ended without submitting",
    State.FAILED.value: "ended; see `apply audit`",
    State.UNSUPPORTED_FORM.value: "apply by hand using the job link",
    State.JOB_CLOSED.value: "the posting is closed; nothing to do",
}
_REOPEN_STATES: Final = frozenset({State.OPENING, State.FILLING, State.FILLED_AWAITING_USER})


class ApplyServiceError(OdysseanError):
    """A request that cannot be carried out (unknown id, wrong state); maps to exit code 1."""


class NoFormSchemaError(ApplyServiceError):
    """The site publishes no form schema a script can read; a higher tier may still manage."""


class ManualApplyError(OdysseanError):
    """The job is not automatable here (allowlist, adapter); the link is kept. Exit code 3."""

    exit_code = EXIT_POLICY_REFUSAL


EnvFactory = Callable[[Settings, ApplySettings], ApplyEnvironment]
ConsentPrompt = Callable[[ConsentText], bool]
# SPEC-006 FR-7: builds a mapper for unmapped fields around the consented, gated client.
MapperFactory = Callable[[AnswerLLM], UnmappedMapper]


class ApplyContext:
    """An opened apply store with its audit log; the environment is built on first use."""

    def __init__(
        self,
        settings: Settings,
        apply_settings: ApplySettings,
        engine: Engine,
        env_factory: EnvFactory,
    ) -> None:
        self.settings = settings
        self.apply_settings = apply_settings
        self.engine = engine
        self.audit = AuditLog(engine, store_plain_values=apply_settings.audit.store_plain_values)
        self._env_factory = env_factory

    @functools.cached_property
    def env(self) -> ApplyEnvironment:
        return self._env_factory(self.settings, self.apply_settings)

    def flow(self) -> HandWrittenFlow:
        return HandWrittenFlow(self.engine, self.audit)


@contextmanager
def apply_session(
    settings: Settings,
    env_factory: EnvFactory,
    *,
    interactive: bool,
    show: Callable[[str], None],
    confirm: Callable[[], bool],
) -> Iterator[ApplyContext]:
    """The gate every `apply` command passes: feature flag, then acknowledgement (FR-26)."""
    if not settings.features.assisted_apply:
        raise ApplyRefusedError(FEATURE_DISABLED_MESSAGE)
    apply_settings = load_apply_settings()
    engine = open_apply_store(settings)
    try:
        gate_apply_command(
            enabled=True,
            store=AckStore(engine),
            interactive=interactive,
            show=show,
            confirm=confirm,
        )
        context = ApplyContext(settings, apply_settings, engine, env_factory)
        record_cap_changes(context.audit, apply_settings)
        # SPEC-006 3.1: an automatic mode is audited as a config change on first use (the
        # notice was checked just above); with both modes manual this does nothing.
        require_auto_allowed(engine, context.audit, apply_settings)
        yield context
    finally:
        engine.dispose()


def notice_acknowledged(settings: Settings) -> bool:
    """Whether the current responsible-use notice has been accepted (SPEC-006 FR-2)."""
    if not settings.features.assisted_apply:
        raise ApplyRefusedError(FEATURE_DISABLED_MESSAGE)
    engine = open_apply_store(settings)
    try:
        return AckStore(engine).is_acknowledged(NOTICE_VERSION)
    finally:
        engine.dispose()


def acknowledge_notice(settings: Settings) -> None:
    """Record that the user accepted the notice; the CLI and the UI both call this."""
    if not settings.features.assisted_apply:
        raise ApplyRefusedError(FEATURE_DISABLED_MESSAGE)
    engine = open_apply_store(settings)
    try:
        AckStore(engine).acknowledge(NOTICE_VERSION)
    finally:
        engine.dispose()


# ---- stored CV and profile -------------------------------------------------------------------


@dataclass(frozen=True)
class StoredCv:
    profile: CandidateProfile
    file: CvFile | None


def load_stored_cv(ctx: ApplyContext) -> StoredCv:
    """The latest CV's profile and stored file (the apply store is the CV store)."""
    cv_id = resolve_cv_id(ctx.engine, None)
    profile = load_profile(ctx.engine, cv_id)
    if profile is None:
        raise ProfileNotFound(NO_CV_MESSAGE)
    with ctx.engine.connect() as conn:
        row = conn.execute(select(cv_file).where(cv_file.c.cv_id == cv_id)).first()
    file = None if row is None else CvFile(Path(row.stored_path), row.content_hash)
    return StoredCv(profile, file)


def _require_application(ctx: ApplyContext, application_id: str) -> None:
    with ctx.engine.connect() as conn:
        found = conn.execute(
            select(applications.c.application_id).where(
                applications.c.application_id == application_id
            )
        ).first()
    if found is None:
        raise ApplyServiceError(f"no such application: {application_id[:40]!r}")


# ---- drafting ---------------------------------------------------------------------------------


class _DraftingLLM:
    """The gated client as the answer drafter sees it: any refusal turns drafting off.

    No provider, a missing key and a blocked redaction gate all mean "do not draft"; the fields
    then go to the user (`needs_user`) and the reason is kept so the CLI can say why. A configured
    cloud adapter without consent is not handled here: `_drafting` refuses it up front (exit 3).
    """

    def __init__(self, inner: AnswerLLM | None, reason: str | None = None) -> None:
        self._inner = inner
        self.reason = reason if inner is None else None
        if inner is None and reason is None:
            self.reason = "no LLM provider is configured"

    @property
    def enabled(self) -> bool:
        return self._inner is not None and self.reason is None and self._inner.enabled

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        if self._inner is None or self.reason is not None:
            raise LLMDisabledError(self.reason or "drafting is off")
        try:
            return await self._inner.complete(prompt, max_output_tokens=max_output_tokens)
        except ConsentRefusedError as error:
            self.reason = f"no consent for {error.provider} ({error.reason})"
        except GateBlockedError as error:
            self.reason = f"redaction gate blocked the prompt ({error.reason})"
        raise LLMDisabledError(self.reason)


def _drafting(
    ctx: ApplyContext, profile: CandidateProfile, *, interactive: bool, prompt: ConsentPrompt
) -> tuple[_DraftingLLM, ScoringView]:
    """The drafter and the redacted view it may see; an empty view when drafting is off."""
    if ctx.settings.llm.provider == "none":
        return _DraftingLLM(None), ScoringView()
    # AC-16: consent comes first, before any adapter is built, so a refusal (exit 3) cannot be
    # masked by an adapter that is not installed (`LLMUnavailableError` would turn drafting off).
    require_consent(ctx.settings, ctx.engine, LLMAccess(prompt=prompt, interactive=interactive))
    gate = RedactionGate(installed_redactor(ctx.settings))
    terms = tuple(r.employer for r in profile.roles)
    try:
        client = build_gated_llm(
            ctx.settings,
            engine=ctx.engine,
            gate=gate,
            context=GateContext(profile.identity, profile.user_facts, terms),
            prompt=prompt,
            interactive=interactive,
        )
        return _DraftingLLM(client), build_scoring_view(profile, gate)
    except (LLMError, GateBlockedError) as error:
        return _DraftingLLM(None, f"{type(error).__name__}: {error}"[:200]), ScoringView()


# ---- plan -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanOutcome:
    result: PlanResult
    drafting_note: str | None = None
    # SPEC-006 3.1: set only with `approval_mode = "auto"`; says whether the plan was approved
    # without the user and, if not, the reason codes.
    auto_approval: AutoApproval | None = None

    @property
    def exit_code(self) -> int:
        """0 for a plan; 3 for a duplicate (policy); 1 for any other blocker."""
        if self.result.plan is not None:
            return 0
        codes = {b.code for b in self.result.blockers}
        return EXIT_POLICY_REFUSAL if DUPLICATE_CODE in codes else 1


def _schema_loader(ctx: ApplyContext, job: JobSummary) -> tuple[AtsAdapter, SchemaLoader]:
    """The adapter and a loader for its form, or `ManualApplyError` with the link kept."""
    url = job.apply_url
    if not url or not ctx.env.allowlist.permits(url):
        shown = url or "(the job has no apply link)"
        raise ManualApplyError(f"not automatable (host not allowlisted); apply manually: {shown}")
    adapter = ctx.env.registry.for_url(url, ctx.apply_settings)
    if adapter is None:
        raise ManualApplyError(f"no enabled adapter for this site; apply manually: {url}")
    loader = ctx.env.schema_loader(adapter, url)
    if loader is None:
        raise NoFormSchemaError(
            f"{adapter.name} publishes no public form schema, so the form cannot be planned "
            f"without a browser; apply manually: {url}"
        )
    return adapter, loader


def _remember_labels(
    ctx: ApplyContext, application_id: str, schema: FormSchema, excerpts: dict[str, str]
) -> None:
    labels = {f.field_id: f.label for f in schema.fields}
    with ctx.engine.begin() as conn:
        conn.execute(
            insert(application_events).values(
                application_id=application_id,
                event_type=LABELS_EVENT,
                at=datetime.now(UTC),
                detail={"labels": labels, "excerpts": excerpts},
            )
        )


async def plan_job(
    ctx: ApplyContext,
    job_id: str,
    *,
    override_duplicate: bool = False,
    interactive: bool = False,
    consent_prompt: ConsentPrompt = lambda _text: False,
    mapper_for: MapperFactory | None = None,
) -> PlanOutcome:
    """Dry-run plan for a stored job; registers an application awaiting approval (FR-2).

    `mapper_for` (SPEC-006 FR-7) is given the same gated client the drafter uses and returns a
    mapper for the fields the rules left open; without it this is the rules-only plan.
    """
    job, cluster = lookup_job(ctx.settings, job_id)
    adapter, loader = _schema_loader(ctx, job)
    stored = load_stored_cv(ctx)
    llm, view = _drafting(ctx, stored.profile, interactive=interactive, prompt=consent_prompt)
    seen: list[FormSchema] = []

    async def capture() -> FormSchema:
        schema = await loader()
        seen.append(schema)
        return schema

    result = await plan_application(
        PlanRequest(
            job_id=job.job_id,
            employer=job.company_name,
            apply_url=str(job.apply_url),
            adapter=adapter,
            profile=stored.profile,
            view=view,
            load_schema=capture,
            fetch_posting=ctx.env.fetch_posting,
            engine=ctx.engine,
            audit=ctx.audit,
            settings=ctx.apply_settings,
            llm=llm,
            cluster_job_ids=cluster,
            job_excerpt=job.description_text,
            override_duplicate=override_duplicate,
            cv_file_label=CV_UPLOAD_LABEL if stored.file is not None else None,
            map_unmapped=None if mapper_for is None else mapper_for(llm),
        )
    )
    if result.plan is not None and seen:
        snippets = build_answer_context(view, job.description_text).snippets
        excerpts = {s.snippet_id: s.text for s in snippets}
        _remember_labels(ctx, result.plan.application_id, seen[0], excerpts)
    note = llm.reason if llm.reason else None
    return PlanOutcome(result, note, _auto_approval(ctx, result, stored.profile))


def _auto_approval(
    ctx: ApplyContext, result: PlanResult, profile: CandidateProfile
) -> AutoApproval | None:
    """Approve the new plan without the user when `approval_mode` is auto and it qualifies."""
    if result.plan is None or ctx.apply_settings.approval_mode != "auto":
        return None
    return auto_approve(
        ctx.engine, ctx.audit, ctx.apply_settings, result.plan.application_id, profile
    )


def review_pack(ctx: ApplyContext, application_id: str) -> str:
    """The plain-text review pack of the current plan (edits included)."""
    _require_application(ctx, application_id)
    plan = _plan_of(ctx, application_id)
    labels, excerpts = _stored_labels(ctx, application_id)
    return render_text(plan.fields, labels, excerpts)


def review_rows(ctx: ApplyContext, application_id: str) -> list[dict[str, object]]:
    """The review pack as structured rows (what the UI renders); same data as `review_pack`."""
    _require_application(ctx, application_id)
    plan = _plan_of(ctx, application_id)
    labels, excerpts = _stored_labels(ctx, application_id)
    return [row_dict(f, labels.get(f.field_id, f.field_id), excerpts) for f in plan.fields]


def _plan_of(ctx: ApplyContext, application_id: str) -> ApplicationPlan:
    try:
        return load_plan(ctx.engine, application_id)
    except PlanNotFoundError as error:
        raise ApplyServiceError("no plan is stored for this application") from error


def _stored_labels(ctx: ApplyContext, application_id: str) -> tuple[dict[str, str], dict[str, str]]:
    with ctx.engine.connect() as conn:
        detail = conn.execute(
            select(application_events.c.detail)
            .where(
                application_events.c.application_id == application_id,
                application_events.c.event_type == LABELS_EVENT,
            )
            .order_by(application_events.c.id.desc())
            .limit(1)
        ).scalar_one_or_none()
    if detail is None:
        return {}, {}
    return dict(detail.get("labels", {})), dict(detail.get("excerpts", {}))


# ---- approve, edit, reject --------------------------------------------------------------------


def revise_plan(
    ctx: ApplyContext,
    application_id: str,
    *,
    edits: Mapping[str, str] | None = None,
    rejects: Sequence[str] = (),
) -> ApplicationPlan:
    """Apply the user's edits and rejections to the stored plan (each voids a standing approval)."""
    _require_application(ctx, application_id)
    for field_id, value in (edits or {}).items():
        edit_field(ctx.engine, ctx.audit, application_id, field_id, value)
    for field_id in rejects:
        reject_field(ctx.engine, ctx.audit, application_id, field_id)
    return _plan_of(ctx, application_id)


def approve_application(ctx: ApplyContext, application_id: str) -> str:
    """Record explicit approval of the plan as it stands; returns the approved-set hash."""
    _require_application(ctx, application_id)
    return approve(ctx.engine, ctx.audit, application_id, load_stored_cv(ctx).profile)


# ---- open -------------------------------------------------------------------------------------


def open_application(ctx: ApplyContext, application_id: str, *, fill: bool) -> OpenResult:
    """Open the approved application and pre-fill it; never submits (FR-2, FR-25).

    Order: `--fill` given, valid approval (exit 3), caps (exit 3), allowlist, then the browser.
    The caller owns the returned session and closes it when the user is done.
    """
    if not fill:
        raise ApplyRefusedError("`apply open` only works with --fill; there is no other mode")
    _require_application(ctx, application_id)
    stored = load_stored_cv(ctx)
    plan = verify_approval(ctx.engine, ctx.audit, application_id, stored.profile)
    state = ctx.flow().state_of(application_id)
    if state not in _REOPEN_STATES:
        CapGuard(ctx.engine, ctx.apply_settings).check_can_open(application_id)
    env = ctx.env
    url = str(plan.apply_url)
    adapter = env.registry.get(plan.ats)
    if adapter is None or not env.allowlist.permits(url):
        raise ApplyRefusedError(f"the apply link is not on the allowlist; apply manually: {url}")
    pacer = HostPacer(ctx.apply_settings.nav_min_interval_s)
    host = host_of(url) or ""
    return open_and_fill(
        OpenRequest(
            application_id=application_id,
            engine=ctx.engine,
            audit=ctx.audit,
            profile=stored.profile,
            adapter=adapter,
            allowlist=env.allowlist,
            opener=env.opener,
            staging_dir=ctx.settings.data_dir / STAGING_DIRNAME,
            cv=stored.file,
            harness_headless=env.harness_headless,
            pace=lambda: pacer.wait(host),
        )
    )


@dataclass(frozen=True)
class OpenSessionReport:
    """What one open-and-fill session did, from the browser opening to its closing."""

    opened_state: State
    final_state: str
    next_step: str
    fallback_url: str | None
    # SPEC-006 3.1: what the automatic-submit step did; None when `submit_mode` is manual or the
    # form never reached `filled_awaiting_user`.
    auto_submit: AutoSubmitResult | None = None


OnOpened = Callable[[State, str | None], None]


def run_open_session(
    ctx: ApplyContext,
    application_id: str,
    *,
    fill: bool,
    on_opened: OnOpened | None = None,
) -> OpenSessionReport:
    """Open and fill, keep the browser until the user is done, close it, report the state.

    This is the whole session on the calling thread (the browser API is bound to it). The CLI
    calls it directly; the UI runs it on a worker thread (`apply_fill.start_fill`). How long the
    browser stays open is the environment's `wait_for_user` (SPEC-006 FR-1, FR-4).
    """
    result = open_application(ctx, application_id, fill=fill)
    fallback = None if result.fallback is None else str(result.fallback.apply_url)
    try:
        if on_opened is not None:
            on_opened(result.state, fallback)
        attempt = None
        if result.state is State.FILLED_AWAITING_USER:
            attempt = _auto_submit_filled(ctx, application_id, result)
            if attempt is None or attempt.state in _HANDOVER_STATES:
                ctx.env.wait_for_user(
                    result.session, confirmation_watcher(ctx, application_id, result.session)
                )
    finally:
        result.session.close()
    report = application_status(ctx, application_id)
    return OpenSessionReport(
        result.state, report.application.state, report.next_step, fallback, attempt
    )


# After the automatic-submit step these states still need the user at the open browser: the step
# declined (still filled), met a challenge, or saw no confirmation.
_HANDOVER_STATES: Final = frozenset(
    {State.FILLED_AWAITING_USER, State.BLOCKED_CAPTCHA, State.SUBMIT_UNCONFIRMED}
)


def _auto_submit_filled(
    ctx: ApplyContext, application_id: str, result: OpenResult
) -> AutoSubmitResult | None:
    """SPEC-006 3.1: submit the filled form when `submit_mode` is auto and every check passes.

    With the default `manual` this returns None before anything is read: the user presses Submit.
    """
    if ctx.apply_settings.submit_mode != "auto":
        return None
    adapter = ctx.env.registry.get(_plan_of(ctx, application_id).ats)
    if adapter is None:
        return None
    interval = ctx.apply_settings.nav_min_interval_s
    return auto_submit(
        AutoSubmitRequest(
            application_id=application_id,
            engine=ctx.engine,
            audit=ctx.audit,
            settings=ctx.apply_settings,
            profile=load_stored_cv(ctx).profile,
            adapter=adapter,
            allowlist=ctx.env.allowlist,
            page=result.session.page,
            outcomes=result.outcomes,
            pace=lambda: time.sleep(interval),  # FR-18: pacing holds before the click too
        )
    )


def confirmation_watcher(
    ctx: ApplyContext, application_id: str, session: BrowserSession
) -> Callable[[], None]:
    """A `tick` that observes the user's open browser for confirmation evidence (A37, FR-23).

    It only reads the page; the user alone clicks Submit. Evidence is audited before the state
    moves to `confirmed`, so the user need not run `mark-submitted` by hand.
    """
    plan = _plan_of(ctx, application_id)
    adapter = ctx.env.registry.get(plan.ats)
    if adapter is None:
        return lambda: None
    observer = ConfirmationObserver(ctx.flow(), ctx.audit, ctx.env.allowlist)
    return ConfirmationWatcher(
        application_id=application_id,
        page=session.page,
        adapter=adapter,
        allowlist=ctx.env.allowlist,
        observer=observer,
    ).tick


# ---- tracking ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class StatusReport:
    application: ApplicationRow
    history: tuple[StatusChange, ...]
    next_step: str


def application_status(ctx: ApplyContext, application_id: str) -> StatusReport:
    _require_application(ctx, application_id)
    row = next(r for r in list_applications(ctx.engine) if r.application_id == application_id)
    return StatusReport(
        row, tuple(status_history(ctx.engine, application_id)), NEXT_STEP.get(row.state, "")
    )


def list_all(ctx: ApplyContext, *, state: str | None = None) -> list[ApplicationRow]:
    return list_applications(ctx.engine, state=state)


def funnel_summary(ctx: ApplyContext) -> Funnel:
    return funnel(ctx.engine)


def csv_export(ctx: ApplyContext) -> str:
    return export_csv(ctx.engine)


def set_outcome(ctx: ApplyContext, application_id: str, outcome: str) -> None:
    """The user records what happened; the only way an outcome is ever written (FR-24)."""
    _require_application(ctx, application_id)
    record_outcome(ctx.engine, ctx.audit, application_id, outcome)


def attest_submitted(ctx: ApplyContext, application_id: str) -> State:
    """The user says they submitted: `user_attested`, never `confirmed` (FR-23)."""
    _require_application(ctx, application_id)
    return mark_submitted(ctx.flow(), application_id)


def abandon_application(ctx: ApplyContext, application_id: str) -> State:
    _require_application(ctx, application_id)
    return abandon(ctx.flow(), application_id)


def audit_records(ctx: ApplyContext, application_id: str) -> list[AuditRecord]:
    _require_application(ctx, application_id)
    return ctx.audit.records(application_id)


def verify_audit(ctx: ApplyContext) -> VerifyResult:
    """Check the whole hash chain (it is one chain for the store)."""
    return ctx.audit.verify()


def describe_blockers(blockers: Sequence[Blocker]) -> list[str]:
    return [f"{b.code}: {b.message}" for b in blockers]
