"""Honeypot and sensitive-field classifier (FR-15, A28; T-45).

Pure functions over facts the browser layer reports about one field. A field this module
refuses is never filled, focused or clicked; it is listed in the review pack as `refused` with
the reason code. Page text is untrusted: it is only ever used here to refuse, never to allow.

Design points:
- Honeypots: CSS-hidden, `hidden` attribute, `aria-hidden`, off-screen, zero size, and
  `tabindex=-1` without a visible label. A file input with a visible label is exempt from the
  visual-hiding rules because ATS pages routinely hide the real input behind a styled button
  (the upload step, A41, needs it). `type=hidden` inputs are not user-facing fields and are
  never filled, so they are not classified here.
- Sensitive: password, card, bank, national-identity and credential labels, matched as whole
  phrases after NFKC normalisation, case folding and zero-width stripping, on the label, `name`,
  `id`, `aria-label` and `autocomplete`. Matching ignores label length on purpose: a long prose
  question that mentions "password" is refused too (safe direction).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

REASON_CSS_HIDDEN: Final = "honeypot_css_hidden"
REASON_HIDDEN_ATTR: Final = "honeypot_hidden_attr"
REASON_ARIA_HIDDEN: Final = "honeypot_aria_hidden"
REASON_OFFSCREEN: Final = "honeypot_offscreen"
REASON_ZERO_SIZE: Final = "honeypot_zero_size"
REASON_TABINDEX: Final = "honeypot_tabindex_unlabelled"
CREDENTIALS: Final = "credentials"
PAYMENT: Final = "payment"
BANK: Final = "bank"
NATIONAL_IDENTITY: Final = "national_identity"

_CATEGORY_PHRASES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (
        CREDENTIALS,
        (
            "password",
            "passcode",
            "passphrase",
            "pin",
            "otp",
            "one time code",
            "one time password",
            "2fa",
            "two factor",
            "verification code",
            "api key",
            "secret key",
            "access token",
            "login",
            "log in",
            "sign in",
            "credentials",
        ),
    ),
    (
        PAYMENT,
        (
            "card number",
            "credit card",
            "debit card",
            "cvv",
            "cvc",
            "csc",
            "card verification",
            "card expiry",
            "card expiration",
            "cardholder",
            "payment",
            "billing",
        ),
    ),
    (
        BANK,
        ("iban", "sort code", "account number", "bank account", "routing number", "swift", "bic"),
    ),
    (
        NATIONAL_IDENTITY,
        (
            "national insurance",
            "ni number",
            "nino",
            "social security",
            "ssn",
            "national id",
            "national identity",
            "identity number",
            "passport number",
            "tax identification",
            "tax id",
        ),
    ),
)
_AUTOCOMPLETE_CATEGORY: Final = {
    "current-password": CREDENTIALS,
    "new-password": CREDENTIALS,
    "one-time-code": CREDENTIALS,
    "username": CREDENTIALS,
}


@dataclass(frozen=True)
class FieldFacts:
    """What the browser layer reports about one field (page-controlled, so untrusted)."""

    label: str = ""
    name: str = ""
    element_id: str = ""
    aria_label: str = ""
    autocomplete: str = ""
    input_type: str = "text"
    css_hidden: bool = False
    hidden_attr: bool = False
    aria_hidden: bool = False
    off_screen: bool = False
    zero_size: bool = False
    tabindex: int | None = None
    has_visible_label: bool = True


@dataclass(frozen=True)
class Refusal:
    """Why a field is refused: a stable reason code and its kind."""

    reason: str
    kind: str  # "honeypot" or "sensitive"


def normalise_label(text: str) -> str:
    """NFKC, zero-width stripped, case-folded, punctuation and underscores as spaces."""
    folded = unicodedata.normalize("NFKC", text)
    folded = "".join(c for c in folded if unicodedata.category(c) not in {"Cf", "Cc"})
    return " ".join(re.sub(r"[\W_]+", " ", folded.casefold()).split())


def _contains_phrase(haystack: str, phrase: str) -> bool:
    return f" {phrase} " in f" {haystack} "


def sensitive_category(facts: FieldFacts) -> str | None:
    """The sensitive category of a field (credentials, payment, bank, identity) or None."""
    if facts.input_type.casefold() == "password":
        return CREDENTIALS
    for token in facts.autocomplete.casefold().split():
        if token.startswith("cc-"):
            return PAYMENT
        if token in _AUTOCOMPLETE_CATEGORY:
            return _AUTOCOMPLETE_CATEGORY[token]
    text = normalise_label(" ".join((facts.label, facts.name, facts.element_id, facts.aria_label)))
    for category, phrases in _CATEGORY_PHRASES:
        if any(_contains_phrase(text, phrase) for phrase in phrases):
            return category
    return None


def honeypot_reason(facts: FieldFacts) -> str | None:
    """The first honeypot signal on a field, or None."""
    signals = (
        (facts.css_hidden, REASON_CSS_HIDDEN),
        (facts.hidden_attr, REASON_HIDDEN_ATTR),
        (facts.aria_hidden, REASON_ARIA_HIDDEN),
        (facts.off_screen, REASON_OFFSCREEN),
        (facts.zero_size, REASON_ZERO_SIZE),
    )
    reason = next((code for flag, code in signals if flag), None)
    if reason is not None:
        exempt = facts.input_type.casefold() == "file" and facts.has_visible_label
        return None if exempt else reason
    if facts.tabindex is not None and facts.tabindex < 0 and not facts.has_visible_label:
        return REASON_TABINDEX
    return None


def classify_field(facts: FieldFacts) -> Refusal | None:
    """Refuse a field that is a honeypot or asks for credentials, payment or identity data."""
    reason = honeypot_reason(facts)
    if reason is not None:
        return Refusal(reason=reason, kind="honeypot")
    category = sensitive_category(facts)
    if category is not None:
        return Refusal(reason=category, kind="sensitive")
    return None
