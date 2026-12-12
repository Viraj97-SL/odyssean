"""Publication gate (FR-40, NFR-8, ADR-0002): which sources the snapshot may use.

A source is eligible when all of these hold, checked in this order:
1. `publication` is not `never`;
2. its attribution text is not empty;
3. its terms were reviewed within `TOS_REVIEW_MAX_AGE_DAYS` (an overdue review blocks);
4. `aggregate_ok` is always eligible; `aggregate_noncommercial` only when the configured
   `snapshot.use` is `noncommercial`. Unset fails closed.

Asking for an ineligible or unknown source by name raises `PublicationRefusedError` (exit code 3) so
the caller writes nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import date
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict

from atalanta.domain.errors import AtalantaError
from atalanta.domain.policy import (
    TOS_REVIEW_MAX_AGE_DAYS,
    Publication,
    SourcePolicy,
    tos_review_age_days,
)

NONCOMMERCIAL: Final = "noncommercial"


class ExclusionReason(StrEnum):
    PUBLICATION_NEVER = "publication_never"
    ATTRIBUTION_EMPTY = "attribution_empty"
    TOS_REVIEW_OVERDUE = "tos_review_overdue"
    USE_NOT_SET = "noncommercial_use_not_set"
    UNKNOWN_SOURCE = "unknown_source"  # no declared policy: fail closed
    NOT_REQUESTED = "not_requested"  # left out by `--sources`; recorded by the assembler


class SourceExclusion(BaseModel):
    """A source left out of the snapshot, and why (listed in the manifest)."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    reason: ExclusionReason


class GateDecision(BaseModel):
    """Eligible source ids (sorted), exclusions, and the `use` value the decision was made under."""

    model_config = ConfigDict(frozen=True)

    use: str | None
    eligible: tuple[str, ...]
    excluded: tuple[SourceExclusion, ...]

    def reasons(self) -> dict[str, ExclusionReason]:
        return {e.source_id: e.reason for e in self.excluded}


class PublicationRefusedError(AtalantaError):
    """A source named explicitly is not eligible; nothing may be written (exit code 3)."""

    exit_code = 3  # EXIT_POLICY_REFUSAL (SPEC-001 8.3); kept literal so this module stays CLI-free

    def __init__(self, reasons: dict[str, ExclusionReason]) -> None:
        self.reasons = reasons
        detail = ", ".join(f"{s} ({r.value})" for s, r in sorted(reasons.items()))
        super().__init__(f"sources not eligible for the snapshot: {detail}")


def exclusion_reason(
    policy: SourcePolicy, *, use: str | None, today: date
) -> ExclusionReason | None:
    """Why this source may not be published, or None when it may."""
    if policy.publication is Publication.NEVER:
        return ExclusionReason.PUBLICATION_NEVER
    if not policy.attribution.strip():
        return ExclusionReason.ATTRIBUTION_EMPTY
    if tos_review_age_days(policy, today=today) > TOS_REVIEW_MAX_AGE_DAYS:
        return ExclusionReason.TOS_REVIEW_OVERDUE
    if policy.publication is Publication.AGGREGATE_NONCOMMERCIAL and use != NONCOMMERCIAL:
        return ExclusionReason.USE_NOT_SET
    return None


def evaluate_gate(
    policies: Iterable[SourcePolicy],
    *,
    use: str | None,
    today: date,
    requested: Collection[str] | None = None,
) -> GateDecision:
    """Decide eligibility for every declared source; `requested` narrows the run (`--sources`)."""
    if use is not None and use != NONCOMMERCIAL:
        raise ValueError(f"snapshot.use must be {NONCOMMERCIAL!r} or unset, got {use!r}")
    by_id = {p.source_id: p for p in policies}
    reasons = {s: exclusion_reason(p, use=use, today=today) for s, p in by_id.items()}
    if requested is not None:
        _refuse_forced(requested, by_id, reasons)
        by_id = {s: p for s, p in by_id.items() if s in set(requested)}
    return GateDecision(
        use=use,
        eligible=tuple(sorted(s for s in by_id if reasons[s] is None)),
        excluded=tuple(
            SourceExclusion(source_id=s, reason=r)
            for s in sorted(by_id)
            if (r := reasons[s]) is not None
        ),
    )


def _refuse_forced(
    requested: Collection[str],
    by_id: dict[str, SourcePolicy],
    reasons: dict[str, ExclusionReason | None],
) -> None:
    refused: dict[str, ExclusionReason] = {}
    for source in requested:
        if source not in by_id:
            refused[source] = ExclusionReason.UNKNOWN_SOURCE
        elif (reason := reasons[source]) is not None:
            refused[source] = reason
    if refused:
        raise PublicationRefusedError(refused)
