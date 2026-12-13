"""Match actions: run, list and explain (FR-21, FR-23, FR-24, FR-25, C70).

`run_matching` builds the redacted `ScoringView` from the stored profile (fail closed on the
user's own identifiers), applies the profile's preferences as hard filters and runs the
orchestrator against the jobs database, which it only reads. `explain_match` rebuilds the
structured explanation and gap list for one job from the redacted view, runs the faithfulness
check and counts what it dropped as `explanation_claims_dropped`. Everything is local unless the
caller passes an `LLMAccess` and turns on the judge (`matching.llm_judge_enabled`) or the
rephrase (`matching.llm_rephrase_enabled`): then a gated client is built (consent first, FR-10)
and the judge scores are cached in the CV store by content hash.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.config.settings import Settings
from odyssean.cv.parse import span_basis_text
from odyssean.cv.profile_store import load_profile
from odyssean.domain.errors import ProfileNotFound
from odyssean.domain.job import Job
from odyssean.explain.explanation import Explanation, build_explanation, cv_spans_from_profile
from odyssean.explain.faithfulness import check_faithfulness
from odyssean.explain.gaps import EvidenceGraph, Gap, analyse_gaps, job_requirements
from odyssean.explain.rephrase import rephrase
from odyssean.llm.sync import run_sync
from odyssean.match.candidates import load_jobs
from odyssean.match.filters import HardFilters
from odyssean.match.judge_cache import PersistentJudgeCache
from odyssean.match.results import Mark, ResultsStore, StoredMatch
from odyssean.match.run import MatchOutcome, MatchRequest, MatchServices, run_match
from odyssean.match.services import build_match_services
from odyssean.privacy.gate import RedactionGate
from odyssean.privacy.log_guard import guard_profile_in_logs
from odyssean.privacy.redaction import Redactor
from odyssean.profile.models import CandidateProfile, ScoringView
from odyssean.profile.scoring_view import build_scoring_view
from odyssean.reference.loader import esco_relations
from odyssean.services import cv as cv_service
from odyssean.services import llm as llm_service
from odyssean.services.store import cv_engine, resolve_cv_id
from odyssean.storage.cv_counters import bump_counter
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table

CLAIMS_DROPPED: Final = "explanation_claims_dropped"
STALE_CORPUS_DAYS: Final = 14  # no posting seen for this long: the stored jobs may be out of date


@dataclass(frozen=True)
class MatchRunResult:
    cv_id: str
    outcome: MatchOutcome


@dataclass(frozen=True)
class ListedMatch:
    match: StoredMatch
    job: Job | None  # None when the job has since left the jobs database


@dataclass(frozen=True)
class MatchListing:
    cv_id: str
    run_id: str | None
    status: str | None
    entries: list[ListedMatch]


@dataclass(frozen=True)
class MatchExplanation:
    job: Job
    match: StoredMatch | None
    explanation: Explanation
    gaps: list[Gap]
    dropped: int
    rephrase_status: str | None = None  # None: the LLM rephrase was not asked for
    rephrase_reason: str | None = None  # why it was skipped, degraded or refused


@dataclass(frozen=True)
class CorpusStatus:
    """How fresh the stored postings are; `stale` also covers an empty or missing jobs table."""

    latest_seen: datetime | None
    age_days: int | None
    stale: bool


@contextmanager
def _job_engine(settings: Settings) -> Iterator[Engine]:
    engine = create_db_engine(settings)
    try:
        yield engine
    finally:
        engine.dispose()


def _now() -> datetime:
    return datetime.now(UTC)


def local_view(profile: CandidateProfile) -> ScoringView:
    """The redacted view for local scoring. No name model is required, because nothing leaves
    the machine; the gate still refuses if the user's own identifiers survive redaction."""
    return build_scoring_view(profile, RedactionGate(Redactor(), require_model_detector=False))


def filters_from(profile: CandidateProfile) -> HardFilters:
    prefs = profile.preferences
    return HardFilters(
        locations=tuple(prefs.locations),
        work_models=tuple(prefs.work_models),
        salary_floor_gbp=prefs.salary_floor_gbp,
        seniority_min=prefs.seniority_min,
        seniority_max=prefs.seniority_max,
        needs_sponsorship=prefs.needs_sponsorship,
    )


def _services(
    settings: Settings,
    engine: Engine,
    cv_id: str,
    profile: CandidateProfile,
    access: llm_service.LLMAccess | None,
    gate: RedactionGate | None,
) -> MatchServices:
    if access is None:
        return build_match_services(settings)
    client = llm_service.build_client(settings, engine, profile, access, gate=gate)
    return build_match_services(
        settings, llm=client, judge_cache=PersistentJudgeCache(engine, cv_id)
    )


def run_matching(
    settings: Settings,
    cv_id: str | None = None,
    *,
    top: int | None = None,
    services: MatchServices | None = None,
    llm_access: llm_service.LLMAccess | None = None,
    gate: RedactionGate | None = None,
) -> MatchRunResult:
    """Match the CV against the stored jobs and persist the ranked results.

    With `llm_access` and `matching.llm_judge_enabled` the LLM judge scores the top results
    (consent is checked first and refusal raises `ConsentRefusedError`); its scores are cached
    in the CV store. Explicit `services` win over both.
    """
    access = llm_access if settings.matching.llm_judge_enabled else None
    with cv_engine(settings) as engine, _job_engine(settings) as jobs:
        if access is not None:
            llm_service.require_consent(settings, engine, access)
        resolved = resolve_cv_id(engine, cv_id)
        profile = load_profile(engine, resolved)
        if profile is None:
            raise ProfileNotFound("no profile is stored for this CV")
        guard_profile_in_logs(profile)
        request = MatchRequest(
            cv_id=resolved,
            view=local_view(profile),
            filters=filters_from(profile),
            run_id=uuid.uuid4().hex,
            top=top,
        )
        outcome = run_match(
            request,
            job_engine=jobs,
            cv_engine=engine,
            settings=settings.matching,
            services=services or _services(settings, engine, resolved, profile, access, gate),
        )
    return MatchRunResult(resolved, outcome)


def list_matches(
    settings: Settings,
    cv_id: str | None = None,
    *,
    saved_only: bool = False,
    include_dismissed: bool = False,
) -> MatchListing:
    """The latest finished run's ranked results, with each job's title and employer."""
    with cv_engine(settings) as engine, _job_engine(settings) as jobs:
        resolved = resolve_cv_id(engine, cv_id)
        store = ResultsStore(engine)
        run_id = store.latest_run_id(resolved)
        rows = store.list_results(
            resolved, run_id=run_id, saved_only=saved_only, include_dismissed=include_dismissed
        )
        manifest = store.manifest(run_id) if run_id else None
        with jobs.connect() as conn:
            by_id = {j.job_id: j for j in load_jobs(conn, [r.job_id for r in rows])}
    status = str(manifest["status"]) if manifest and "status" in manifest else None
    entries = [ListedMatch(row, by_id.get(row.job_id)) for row in rows]
    return MatchListing(resolved, run_id, status, entries)


def _forbidden(profile: CandidateProfile) -> list[str]:
    identity = profile.identity
    values = (
        identity.name, identity.email, identity.phone,
        identity.address, identity.postcode, identity.linkedin,
    )  # fmt: skip
    return [v for v in values if v]


def explain_match(
    settings: Settings,
    job_id: str,
    cv_id: str | None = None,
    *,
    llm_access: llm_service.LLMAccess | None = None,
    gate: RedactionGate | None = None,
) -> MatchExplanation:
    """Explanation and gaps for `job_id`, after the faithfulness check (FR-25).

    With `llm_access` and `matching.llm_rephrase_enabled` the wording may be rewritten by the
    model (C61); the structure is kept and any doubt falls back to the structured text.
    """
    access = llm_access if settings.matching.llm_rephrase_enabled else None
    profile, cv_text = cv_service.load_cv_text(settings, cv_id)
    view = local_view(profile)
    with cv_engine(settings) as engine, _job_engine(settings) as jobs:
        if access is not None:
            llm_service.require_consent(settings, engine, access)
        resolved = resolve_cv_id(engine, cv_id)
        with jobs.connect() as conn:
            found = load_jobs(conn, [job_id])
        if not found:
            raise ProfileNotFound(f"no such job: {job_id}")
        posting = found[0]
        store = ResultsStore(engine)
        row = next((r for r in store.list_results(resolved, include_dismissed=True)
                    if r.job_id == job_id), None)  # fmt: skip
        applied = row.detail.get("applied_filters", []) if row else []
        draft = build_explanation(
            view, posting, cv_spans=cv_spans_from_profile(profile), applied_filters=applied
        )
        graph = EvidenceGraph.from_relations(esco_relations())
        gaps = analyse_gaps(view, job_requirements(posting), posting, graph)
        checked = check_faithfulness(
            draft,
            gaps,
            job=posting,
            cv_text=span_basis_text(cv_text),
            view=view,
            forbidden=_forbidden(profile),
        )
        bump_counter(engine, CLAIMS_DROPPED, checked.dropped, _now())
        shown, shown_gaps, status, reason = checked.explanation, checked.gaps, None, None
        if access is not None:
            client = llm_service.build_client(settings, engine, profile, access, gate=gate)
            worded = run_sync(
                lambda: rephrase(
                    checked.explanation,
                    checked.gaps,
                    client,
                    job=posting,
                    cv_text=span_basis_text(cv_text),
                    view=view,
                    forbidden=_forbidden(profile),
                )
            )
            shown, shown_gaps, status, reason = (
                worded.explanation, worded.gaps, worded.status, worded.reason,
            )  # fmt: skip
    return MatchExplanation(posting, row, shown, shown_gaps, checked.dropped, status, reason)


def mark_job(settings: Settings, job_id: str, mark: Mark | None, cv_id: str | None = None) -> None:
    """Dismiss or save a job from the latest run, or clear its mark (`mark=None`; FR-30).

    Marks only filter the list; they never change a rank or a score (open question 6).
    """
    with cv_engine(settings) as engine:
        resolved = resolve_cv_id(engine, cv_id)
        store = ResultsStore(engine)
        known = {r.job_id for r in store.list_results(resolved, include_dismissed=True)}
        if job_id not in known:
            raise ProfileNotFound(f"no such match: {job_id}")
        if mark is None:
            store.clear_mark(resolved, job_id)
        elif mark == "dismissed":
            store.dismiss(resolved, job_id, _now())
        else:
            store.save(resolved, job_id, _now())


def corpus_status(settings: Settings, *, now: datetime | None = None) -> CorpusStatus:
    """When a posting was last seen, and whether that is older than `STALE_CORPUS_DAYS`."""
    current = now or _now()
    try:
        with _job_engine(settings) as jobs, jobs.connect() as conn:
            latest: datetime | None = conn.execute(
                select(func.max(job_table.c.last_seen_at))
            ).scalar()
    except (OperationalError, ProgrammingError):
        return CorpusStatus(None, None, True)
    if latest is None:
        return CorpusStatus(None, None, True)
    seen = latest if latest.tzinfo else latest.replace(tzinfo=UTC)
    age = (current - seen).days
    return CorpusStatus(seen, age, current - seen > timedelta(days=STALE_CORPUS_DAYS))
