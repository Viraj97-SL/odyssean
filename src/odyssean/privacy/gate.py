"""The redaction gate and residual-identifier scan (C35, FR-9, T-34).

Nothing derived from a CV reaches a non-local LLM unless it has passed through here. The gate
fails closed: an exception in redaction, a missing model detector (when one is required), or any
residual of the profile's own name, email, phone, address, postcode or profile URL blocks the
call. Errors carry the reason and the kinds of identifier, never their values. A destination
is exempt only when the caller declares it `local` (a loopback adapter, FR-10).
"""

from __future__ import annotations

import re
from typing import Final, Literal

from odyssean.privacy.redaction import RedactedText, Redactor
from odyssean.profile.models import Identity, UserFacts

BlockReason = Literal["redaction_failed", "model_missing", "residual_identifier"]
MIN_NAME_TOKEN: Final = 3
MIN_PHONE_DIGITS: Final = 7
PHONE_TAIL_DIGITS: Final = 9
MIN_ADDRESS_FRAGMENT: Final = 4
MIN_USER_FACT_CHARS: Final = 4
_NON_DIGIT: Final = re.compile(r"\D+")
_SPACE: Final = re.compile(r"\s+")


class GateBlockedError(Exception):
    """The gate refused to release text. `kinds` names identifier kinds, never their values."""

    def __init__(self, reason: BlockReason, kinds: tuple[str, ...] = ()) -> None:
        detail = f" ({', '.join(kinds)})" if kinds else ""
        super().__init__(f"redaction gate blocked the call: {reason}{detail}")
        self.reason: BlockReason = reason
        self.kinds = kinds


def _squash(text: str) -> str:
    return _SPACE.sub(" ", text.casefold()).strip()


def _has_word(haystack: str, needle: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack))


def _name_found(folded: str, name: str) -> bool:
    tokens = [t for t in re.split(r"[\s,.-]+", _squash(name)) if len(t) >= MIN_NAME_TOKEN]
    return _squash(name) in folded or any(_has_word(folded, t) for t in tokens)


def _email_found(folded: str, email: str) -> bool:
    address = email.casefold().strip()
    return address in folded or (
        "@" in address
        and len(address.split("@")[0]) >= MIN_NAME_TOKEN
        and address.split("@")[0] in folded
    )


def _phone_found(text: str, phone: str) -> bool:
    digits = _NON_DIGIT.sub("", phone)
    if len(digits) < MIN_PHONE_DIGITS:
        return False
    return digits[-PHONE_TAIL_DIGITS:] in _NON_DIGIT.sub("", text)


def _address_found(folded: str, address: str) -> bool:
    """Street-line fragments (those with a house number); a bare city is not identifying."""
    parts = [_squash(p) for p in address.split(",")]
    return any(
        len(p) >= MIN_ADDRESS_FRAGMENT and any(c.isdigit() for c in p) and p in folded
        for p in parts
    )


def _linkedin_found(folded: str, url: str) -> bool:
    slug = url.rstrip("/").rsplit("/", 1)[-1].casefold()
    return len(slug) >= MIN_ADDRESS_FRAGMENT and slug in folded


def _user_fact_found(folded: str, facts: UserFacts | None) -> bool:
    """User facts (right to work, notice period) never go into a prompt, local or not (FR-5)."""
    if facts is None:
        return False
    values = (facts.right_to_work, facts.notice_period)
    return any(v and len(v) >= MIN_USER_FACT_CHARS and _squash(v) in folded for v in values)


def find_residuals(
    text: str, identity: Identity, user_facts: UserFacts | None = None
) -> tuple[str, ...]:
    """Kinds of the user's identifiers (and user facts) still in `text`; values never returned."""
    folded = _squash(text)
    compact = folded.replace(" ", "")
    checks: list[tuple[str, bool]] = [
        ("name", bool(identity.name) and _name_found(folded, identity.name or "")),
        ("email", bool(identity.email) and _email_found(folded, identity.email or "")),
        ("phone", bool(identity.phone) and _phone_found(text, identity.phone or "")),
        ("address", bool(identity.address) and _address_found(folded, identity.address or "")),
        (
            "postcode",
            bool(identity.postcode)
            and _squash(identity.postcode or "").replace(" ", "") in compact,
        ),
        ("linkedin", bool(identity.linkedin) and _linkedin_found(folded, identity.linkedin or "")),
        ("user_fact", _user_fact_found(folded, user_facts)),
    ]
    return tuple(kind for kind, hit in checks if hit)


class RedactionGate:
    """Redact, then refuse to release anything that still contains the user's identifiers."""

    def __init__(self, redactor: Redactor, *, require_model_detector: bool = True) -> None:
        self._redactor = redactor
        self._require_model = require_model_detector

    def prepare(
        self,
        text: str,
        identity: Identity,
        *,
        user_facts: UserFacts | None = None,
        protected_terms: tuple[str, ...] = (),
        local: bool = False,
    ) -> RedactedText:
        """Return the redacted text, or raise `GateBlockedError`. `local=True` skips redaction."""
        if local:
            exempt = find_residuals(text, Identity(), user_facts)
            if exempt:
                raise GateBlockedError("residual_identifier", exempt)
            return RedactedText(text=text, mapping={}, counts={}, redactor_version="local-exempt")
        if self._require_model and not self._redactor.has_model_detector:
            raise GateBlockedError("model_missing")
        try:
            redacted = self._redactor.redact(text, protected_terms=protected_terms)
        except Exception:  # noqa: BLE001 - fail closed on any detector failure; cause not chained
            raise GateBlockedError("redaction_failed") from None
        residual = find_residuals(redacted.text, identity, user_facts)
        if residual:
            raise GateBlockedError("residual_identifier", residual)
        return redacted
