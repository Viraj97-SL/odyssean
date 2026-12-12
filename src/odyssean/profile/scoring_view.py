"""Build the `ScoringView` and guard that scoring stages take nothing richer (C46, FR-26, T-37).

The view is the only input to ranking, rerank, judge and explanation stages. It is built from a
profile with every free-text field passed through the redaction gate (fail closed), has no
identity, contact, protected attribute, user fact or evidence quote, and no graduation year.
Because the name is gone before any model sees the CV, a name swap cannot change a score
(NFR-9). `scoring_stage` marks a function as a stage and rejects, at definition time, a
parameter typed as the full profile, the identity or the user facts.
"""

from __future__ import annotations

import typing
from collections.abc import Callable
from typing import Any

from odyssean.domain.job import Skill
from odyssean.privacy.gate import RedactionGate
from odyssean.profile.models import (
    CandidateProfile,
    Identity,
    ProfileSkill,
    RedactedEducation,
    RedactedRole,
    Role,
    ScoringSkill,
    ScoringView,
    UserFacts,
)

SCORING_STAGES: list[Callable[..., Any]] = []
_FORBIDDEN_INPUTS: tuple[type, ...] = (CandidateProfile, Identity, UserFacts)


def _mentions_forbidden(hint: Any) -> bool:
    if isinstance(hint, type) and issubclass(hint, _FORBIDDEN_INPUTS):
        return True
    return any(_mentions_forbidden(arg) for arg in typing.get_args(hint))


def scoring_stage[F: Callable[..., Any]](func: F) -> F:
    """Register `func` as a scoring stage; refuse parameters that could carry identity."""
    hints = typing.get_type_hints(func)
    hints.pop("return", None)
    for name, hint in hints.items():
        if _mentions_forbidden(hint):
            raise TypeError(
                f"scoring stage {func.__name__!r} parameter {name!r} must be a ScoringView "
                "(or part of one), never the full profile, identity or user facts"
            )
    SCORING_STAGES.append(func)
    return func


class _Redact:
    """Redact one string, or keep None; every call is the fail-closed gate."""

    def __init__(self, gate: RedactionGate, identity: Identity, protected: tuple[str, ...]) -> None:
        self._gate = gate
        self._identity = identity
        self._protected = protected

    def __call__(self, value: str | None) -> str | None:
        if not value:
            return value
        return self._gate.prepare(value, self._identity, protected_terms=self._protected).text

    def required(self, value: str) -> str:
        return self(value) or value


def _skill(item: ProfileSkill, redact: _Redact) -> ScoringSkill:
    skill = Skill(
        label=redact.required(item.skill.label),
        alias=redact(item.skill.alias),
        esco_uri=item.skill.esco_uri,
    )
    return ScoringSkill(
        skill=skill, method=item.method, confidence=item.confidence, strength=item.strength
    )


def _role(role: Role, redact: _Redact) -> RedactedRole:
    return RedactedRole(
        start=role.start,
        end=role.end,
        employer=redact.required(role.employer),
        title=redact.required(role.title),
        description=redact(role.description),
    )


def build_scoring_view(profile: CandidateProfile, gate: RedactionGate) -> ScoringView:
    """The redacted view of `profile`; raises `GateBlockedError` rather than leak an identifier."""
    protected = tuple(
        [r.employer for r in profile.roles] + [e.institution for e in profile.education]
    )
    redact = _Redact(gate, profile.identity, protected)
    return ScoringView(
        summary=redact(profile.summary),
        roles=[_role(r, redact) for r in profile.roles],
        skills=[_skill(s, redact) for s in profile.skills],
        education=[
            RedactedEducation(institution=redact.required(e.institution), degree=redact(e.degree))
            for e in profile.education
        ],
        preferences=profile.preferences,
    )
