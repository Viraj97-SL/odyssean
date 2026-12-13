"""Confirmation evidence (A37; FR-23; T-48): what counts as "the application was received".

A rule needs BOTH a URL path shape and a text marker on a page the allowlist permits, and the
page text must not look like a validation error. Clicks, navigations and a closed browser are
never evidence; nothing here looks at them. The stored evidence is the URL without query or
fragment (they can carry tokens), the observation time, the rule id and a hash of the
normalised page text; the text itself is not kept (SPEC-003 open question 5).

The path shapes and marker wording are working assumptions (A2) until a real confirmation page
is recorded (A66); the localhost mock serves `<group>/<form>/confirmation`.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from urllib.parse import urlsplit

from odyssean.apply.allowlist import Allowlist

_SPACE: Final = re.compile(r"\s+")
_ERROR_MARKERS: Final = (
    "problems with your submission",
    "please fix",
    "there was an error",
    "required field",
    "is required",
)


@dataclass(frozen=True)
class ConfirmationRule:
    """One ATS-specific signal: the path must match and one marker phrase must appear."""

    rule_id: str
    path: re.Pattern[str]
    markers: tuple[str, ...]


@dataclass(frozen=True)
class ConfirmationEvidence:
    url: str
    observed_at: datetime
    rule_id: str
    text_hash: str


def normalise_text(text: str) -> str:
    """NFKC, zero-width characters removed, case-folded, whitespace collapsed."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    visible = "".join(c for c in folded if unicodedata.category(c) != "Cf")
    return _SPACE.sub(" ", visible).strip()


def text_hash(text: str) -> str:
    return hashlib.sha256(normalise_text(text).encode("utf-8")).hexdigest()


def match_rule(rules: tuple[ConfirmationRule, ...], url: str, page_text: str) -> str | None:
    """The id of the first rule that matches both the URL path and the page text."""
    text = normalise_text(page_text)
    if any(marker in text for marker in _ERROR_MARKERS):
        return None
    path = urlsplit(url).path
    for rule in rules:
        if rule.path.fullmatch(path) and any(m in text for m in rule.markers):
            return rule.rule_id
    return None


def collect_evidence(
    rules: tuple[ConfirmationRule, ...],
    allowlist: Allowlist,
    url: str,
    page_text: str,
    observed_at: datetime,
) -> ConfirmationEvidence | None:
    """Evidence for a page, or None. An off-allowlist page is never evidence."""
    if not allowlist.permits(url):
        return None
    rule_id = match_rule(rules, url, page_text)
    if rule_id is None:
        return None
    parts = urlsplit(url)
    stored_url = f"{parts.scheme}://{parts.netloc}{parts.path}"
    return ConfirmationEvidence(stored_url, observed_at, rule_id, text_hash(page_text))
