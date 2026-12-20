"""The shapes agents exchange (SPEC-006 FR-6 to FR-10): every tier reports the same event."""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

DETAIL_CHARS: Final = 300


class Tier(IntEnum):
    SCRIPTS = 1  # deterministic rules and public form schemas
    LLM = 2  # an LLM maps what the rules could not (not built yet)
    BROWSER = 3  # a browser agent drives the page (not built yet)


class Outcome(StrEnum):
    PLANNED = "planned"  # a plan exists and waits for the user's approval
    FAILED = "failed"


class Failure(StrEnum):
    NOT_AUTOMATABLE = "not_automatable"  # host or adapter not supported by this tier
    NO_FORM_SCHEMA = "no_form_schema"  # the site publishes nothing a script can read
    UNSUPPORTED_FORM = "unsupported_form"  # too many required fields could not be mapped
    INVALID_OUTPUT = "invalid_output"  # a model's answer failed its schema
    TRANSIENT = "transient"  # the posting or form could not be read just now
    CHALLENGE = "challenge"  # a CAPTCHA or similar: only the user can go on
    DUPLICATE = "duplicate"
    JOB_CLOSED = "job_closed"
    JOB_NOT_FOUND = "job_not_found"
    PROFILE = "profile"  # the CV or a required profile value is missing
    POLICY = "policy"  # consent, a cap or the allowlist refused
    BUDGET = "budget"
    ERROR = "error"


class Action(StrEnum):
    DONE = "done"
    RETRY = "retry"
    ESCALATE = "escalate"
    HAND_TO_USER = "hand_to_user"
    STOP = "stop"


class TierEvent(BaseModel):
    """What a tier reports about one attempt. `detail` is a short reason, never CV text."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    tier: Tier
    outcome: Outcome
    failure: Failure | None = None
    application_id: str | None = None
    detail: str = Field(default="", max_length=DETAIL_CHARS)


class Decision(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: Action
    reason: str
    next_tier: Tier | None = None


class TaskReport(BaseModel):
    """One job at the end of a run: what happened and what, if anything, the user must do."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    status: str
    tier: Tier | None = None
    attempts: int = 0
    application_id: str | None = None
    user_action: str = ""


class RunReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    tasks: tuple[TaskReport, ...]

    def count(self, status: str) -> int:
        return sum(1 for task in self.tasks if task.status == status)
