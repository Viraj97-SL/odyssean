"""Turn page observations into submission status (A37; FR-23; AC-23; T-48).

By default the tool never submits; the user does (with `submit_mode = "auto"`, SPEC-006 section
3.1, `flow.auto_submit` makes the one click instead). After that, the observer is shown pages and
a flag saying whether a submission was seen (a POST by the page, not a click). Only ATS-specific
confirmation evidence on an allowlisted page makes `confirmed`. A visible submit without evidence
leaves `submit_unconfirmed`; anything else changes nothing. `user_attested` is reachable only
through `attest_submission`, which the user-only `apply mark-submitted` command calls.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.adapters.confirmation import ConfirmationEvidence, collect_evidence
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import ApplyFlow

_OBSERVABLE = frozenset({State.FILLED_AWAITING_USER, State.SUBMIT_UNCONFIRMED})


class ConfirmationObserver:
    def __init__(
        self,
        flow: ApplyFlow,
        audit: AuditLog,
        allowlist: Allowlist,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._flow = flow
        self._audit = audit
        self._allowlist = allowlist
        self._clock = clock

    def observe(
        self,
        application_id: str,
        adapter: AtsAdapter,
        url: str,
        page_text: str,
        *,
        submit_observed: bool,
    ) -> State:
        """Apply one observation; returns the state afterwards."""
        state = self._flow.state_of(application_id)
        if state not in _OBSERVABLE:
            return state
        evidence = collect_evidence(
            adapter.confirmation_rules, self._allowlist, url, page_text, self._clock()
        )
        if evidence is not None:
            return self._confirm(application_id, evidence)
        if submit_observed and state is State.FILLED_AWAITING_USER:
            return self._flow.conclude(
                application_id, State.SUBMIT_UNCONFIRMED, "no confirmation page observed"
            )
        return state

    def _confirm(self, application_id: str, evidence: ConfirmationEvidence) -> State:
        self._audit.append(
            application_id,
            "confirmation_evidence",
            meta={
                "url": evidence.url,
                "observed_at": evidence.observed_at.isoformat(),
                "rule_id": evidence.rule_id,
                "text_hash": evidence.text_hash,
            },
        )
        return self._flow.conclude(application_id, State.CONFIRMED, evidence.rule_id)


def attest_submission(flow: ApplyFlow, application_id: str) -> State:
    """The user says they submitted but no confirmation was seen (`apply mark-submitted`)."""
    return flow.conclude(application_id, State.USER_ATTESTED, "user attestation")
