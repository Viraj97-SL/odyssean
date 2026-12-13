"""Preconditions and duplicate guard (FR-21; AC-21; T-48).

Before planning or filling: the profile must hold the identity values the form requires, the parse
report must not hide dropped fields the form would use, the posting must still be open (re-fetched
through the shared read-only client), and no confirmed, attested or in-flight application may
exist for the job or its dedup cluster. A failure is a `Blocker` with a specific message. Only
the duplicate guard can be overridden, and the override is written to the audit log.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import Final

from sqlalchemy import Engine, select

from odyssean.apply.audit import AuditLog
from odyssean.apply.caps import IN_FLIGHT_STATES
from odyssean.apply.fill.unsupported import assess_text
from odyssean.apply.flow.machine import State
from odyssean.apply.mapping.schema_map import map_schema
from odyssean.apply.models import FormSchema
from odyssean.apply.profile_keys import flatten_profile
from odyssean.apply.store.tables import applications
from odyssean.profile.models import CandidateProfile

IDENTITY_KEYS: Final = frozenset({"full_name", "first_name", "last_name", "email", "phone"})
_HISTORY_KEYS: Final = frozenset(
    {"current_employer", "current_title", "years_experience", "highest_education_level"}
)
_HISTORY_PREFIXES: Final = ("work_history.", "education.")
DUPLICATE_STATES: Final = frozenset(
    {State.CONFIRMED.value, State.USER_ATTESTED.value, State.SUBMIT_UNCONFIRMED.value}
    | set(IN_FLIGHT_STATES)
)


@dataclass(frozen=True)
class PostingPage:
    """The public posting as re-fetched: title and visible text."""

    title: str
    text: str


PostingFetcher = Callable[[str], Awaitable[PostingPage]]


@dataclass(frozen=True)
class Blocker:
    code: str
    message: str


@dataclass(frozen=True)
class PreconditionResult:
    blockers: tuple[Blocker, ...]

    @property
    def ok(self) -> bool:
        return not self.blockers


@dataclass(frozen=True)
class PreconditionInputs:
    job_id: str
    apply_url: str
    schema: FormSchema
    profile: CandidateProfile
    fetch_posting: PostingFetcher
    cluster_job_ids: Collection[str]  # the job's dedup cluster, including `job_id` itself
    engine: Engine
    audit: AuditLog
    override_duplicate: bool = False


def _is_history_key(key: str) -> bool:
    return key in _HISTORY_KEYS or key.startswith(_HISTORY_PREFIXES)


def _missing_identity(inputs: PreconditionInputs) -> Blocker | None:
    mapping = map_schema(inputs.schema)
    required = {f.field_id for f in inputs.schema.fields if f.required and f.visible}
    needed = sorted(
        {m.key for fid, m in mapping.items() if fid in required and m.key in IDENTITY_KEYS if m.key}
    )
    have = flatten_profile(inputs.profile)
    missing = [key for key in needed if key not in have]
    if not missing:
        return None
    return Blocker(
        "missing_identity",
        "the form requires " + ", ".join(missing) + " but the profile has no value; add it first",
    )


def _unverified_dropped(inputs: PreconditionInputs) -> Blocker | None:
    dropped = inputs.profile.parse_report.unverified_dropped
    if dropped == 0:
        return None
    used = {m.key for m in map_schema(inputs.schema).values() if m.key}
    if not any(_is_history_key(key) for key in used):
        return None
    return Blocker(
        "unverified_dropped",
        f"{dropped} parsed CV field(s) could not be verified and were dropped, and this form asks "
        "for work or education details; review the profile first",
    )


async def _posting_blocker(inputs: PreconditionInputs) -> Blocker | None:
    try:
        page = await inputs.fetch_posting(inputs.apply_url)
    except (OSError, ValueError, RuntimeError) as error:
        return Blocker(
            "posting_unreachable",
            f"could not confirm the posting is still open ({type(error).__name__}); try again",
        )
    verdict = assess_text(page.title, page.text)
    if verdict is not None and verdict.state is State.JOB_CLOSED:
        return Blocker("posting_closed", "the posting is closed; nothing to apply to")
    return None


def _duplicates(inputs: PreconditionInputs) -> list[str]:
    ids = {inputs.job_id, *inputs.cluster_job_ids}
    with inputs.engine.connect() as conn:
        rows = conn.execute(
            select(applications.c.application_id).where(
                applications.c.job_id.in_(ids), applications.c.state.in_(DUPLICATE_STATES)
            )
        ).scalars()
        return sorted(rows)


def _duplicate_blocker(inputs: PreconditionInputs) -> Blocker | None:
    matches = _duplicates(inputs)
    if not matches:
        return None
    if inputs.override_duplicate:
        inputs.audit.append(
            None,
            "flag",
            meta={"flag": "duplicate_override", "job_id": inputs.job_id, "matches": matches},
        )
        return None
    return Blocker(
        "duplicate_application",
        "an application for this job or its duplicate posting already exists ("
        + ", ".join(matches)
        + "); override with explicit confirmation",
    )


async def check_preconditions(inputs: PreconditionInputs) -> PreconditionResult:
    """Run every check and report all blockers at once."""
    found = [
        _missing_identity(inputs),
        _unverified_dropped(inputs),
        await _posting_blocker(inputs),
        _duplicate_blocker(inputs),
    ]
    return PreconditionResult(tuple(b for b in found if b is not None))
