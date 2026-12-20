"""The tiers that attempt an application (SPEC-006 FR-6 to FR-8).

Every tier takes a job and reports one `TierEvent`. Tier 1 (`ScriptTier`) is the existing
deterministic flow: it plans the application from the public form schema and leaves it waiting
for the user's approval. Tiers 2 and 3 are not built yet; the analyser hands a task to the user
when the tier it wants does not exist.
"""

from __future__ import annotations

from typing import Final, Protocol

from odyssean.domain.errors import OdysseanError, ProfileNotFound
from odyssean.orchestrator.models import DETAIL_CHARS, Failure, Outcome, Tier, TierEvent
from odyssean.privacy.consent import ConsentRefusedError
from odyssean.services import apply as service
from odyssean.services.apply_jobs import JobNotFoundError

_BLOCKERS: Final = {
    service.DUPLICATE_CODE: Failure.DUPLICATE,
    "posting_closed": Failure.JOB_CLOSED,
    "unsupported_form": Failure.UNSUPPORTED_FORM,
    "missing_identity": Failure.PROFILE,
    "unverified_dropped": Failure.PROFILE,
    "posting_unreachable": Failure.TRANSIENT,
    "schema_unavailable": Failure.TRANSIENT,
}
_ERRORS: Final[tuple[tuple[type[Exception], Failure], ...]] = (
    (JobNotFoundError, Failure.JOB_NOT_FOUND),
    (ProfileNotFound, Failure.PROFILE),
    (service.NoFormSchemaError, Failure.NO_FORM_SCHEMA),
    (service.ManualApplyError, Failure.NOT_AUTOMATABLE),
    (ConsentRefusedError, Failure.POLICY),
)


class ApplyTier(Protocol):
    tier: Tier

    async def attempt(self, ctx: service.ApplyContext, job_id: str) -> TierEvent: ...


def _failure_of(error: Exception) -> Failure:
    return next((code for kind, code in _ERRORS if isinstance(error, kind)), Failure.ERROR)


class ScriptTier:
    """Tier 1: plan from the public form schema with the mapping rules; no model, no browser."""

    tier = Tier.SCRIPTS

    async def attempt(self, ctx: service.ApplyContext, job_id: str) -> TierEvent:
        try:
            outcome = await service.plan_job(ctx, job_id)
        except (OdysseanError, ConsentRefusedError) as error:
            return TierEvent(
                job_id=job_id,
                tier=self.tier,
                outcome=Outcome.FAILED,
                failure=_failure_of(error),
                detail=str(error)[:DETAIL_CHARS],
            )
        plan = outcome.result.plan
        if plan is not None:
            return TierEvent(
                job_id=job_id,
                tier=self.tier,
                outcome=Outcome.PLANNED,
                application_id=plan.application_id,
            )
        blockers = outcome.result.blockers
        codes = [b.code for b in blockers]
        failure = next((_BLOCKERS[c] for c in codes if c in _BLOCKERS), Failure.ERROR)
        detail = "; ".join(service.describe_blockers(blockers))[:DETAIL_CHARS]
        return TierEvent(
            job_id=job_id, tier=self.tier, outcome=Outcome.FAILED, failure=failure, detail=detail
        )
