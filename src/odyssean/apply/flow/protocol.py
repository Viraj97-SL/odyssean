"""The `ApplyFlow` protocol (FR-25): what any orchestration implementation must provide.

The hand-written implementation is the default; a LangGraph one (EXP-017, optional extra only)
must pass the same conformance suite. The protocol covers state and recovery only: the browser,
the filler and the confirmation detector are separate collaborators and never appear here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from odyssean.apply.flow.machine import State

USER_ACTOR: Final = "user"


def approval_meta(approved_set_hash: str, who: str) -> dict[str, str]:
    """The audit payload of an approval; a user approval is recorded as it always was."""
    meta = {"approved_set_hash": approved_set_hash}
    return meta if who == USER_ACTOR else {**meta, "who": who}


@dataclass(frozen=True)
class NewApplication:
    application_id: str
    job_id: str
    employer: str
    source_channel: str
    ats: str


@dataclass(frozen=True)
class ResumeInfo:
    """Where a restarted process picks up, and which fields must not be filled again."""

    state: State
    already_filled: frozenset[str]


class ApplyFlow(Protocol):
    def start(self, application: NewApplication) -> State: ...

    def state_of(self, application_id: str) -> State: ...

    def request_approval(self, application_id: str) -> State:
        """planned -> awaiting_approval."""
        ...

    def approve(
        self, application_id: str, approved_set_hash: str, *, who: str = USER_ACTOR
    ) -> State:
        """awaiting_approval -> approved, recording the approved-set hash.

        `who` is recorded only when it is not the user (SPEC-006: an automatic approval).
        """
        ...

    def invalidate_approval(self, application_id: str) -> State:
        """approved -> awaiting_approval (a value or the profile changed after approval)."""
        ...

    def open_browser(self, application_id: str) -> State:
        """approved -> opening. The only way into the live flow; needs prior approval."""
        ...

    def begin_fill(self, application_id: str) -> State:
        """opening (or blocked_captcha after a user resume) -> filling."""
        ...

    def record_filled(self, application_id: str, field_ids: Sequence[str]) -> None:
        """Persist which fields were filled, so a crash never causes a re-fill."""
        ...

    def finish_fill(self, application_id: str) -> State:
        """filling -> filled_awaiting_user."""
        ...

    def stop(self, application_id: str, state: State, reason: str) -> State:
        """Move to a stop or terminal state (blocked_captcha, unsupported_form, ...)."""
        ...

    def conclude(self, application_id: str, state: State, evidence: str) -> State:
        """Move to confirmed, submit_unconfirmed or user_attested."""
        ...

    def resume(self, application_id: str) -> ResumeInfo:
        """Recover after a kill, a crash or a CAPTCHA stop; never re-fills recorded fields."""
        ...
