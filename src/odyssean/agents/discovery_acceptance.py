"""The acceptance rule for a proposed board (FR-39).

A proposed board is accepted only if, in this order:
1. `verify_board` returned status `ok`;
2. at least one posting was sampled;
3. the board's reported company name matches the proposed name (see `names_match`);
4. at least one sampled posting is in the UK.

Name normalisation: both names go through `normalise_company` (Unicode NFKC, case-fold, "&" to
"and", punctuation dropped, legal suffixes and a leading "the" removed), then spaces are
removed. They match when the reported key equals the key of the proposed name, or of its first
k words (k from 1), because a board that reports only a slug ("larkspur") stands for the
company "Larkspur AI". The reverse is not allowed: a reported name longer than the proposed one
does not match, so "acme" does not vouch for "Acme Dental" and "Acme Dental" does not vouch for
"Acme".
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict

from odyssean.agents.discovery_verify import BoardCheck
from odyssean.normalise.company import normalise_company

ACCEPTED: Final = "accepted"


class Acceptance(BaseModel):
    model_config = ConfigDict(frozen=True)

    accepted: bool
    reason: str


def _words(name: str | None) -> list[str]:
    if not name or not name.strip():
        return []
    try:
        return normalise_company(name).split()
    except ValueError:
        return []


def names_match(proposed: str, reported: str | None) -> bool:
    """True when `reported` is the proposed name or its leading words, after normalisation."""
    reported_key = "".join(_words(reported))
    words = _words(proposed)
    if not reported_key or not words:
        return False
    return any("".join(words[: k + 1]) == reported_key for k in range(len(words)))


def judge(check: BoardCheck, proposed_name: str) -> Acceptance:
    """Apply the four conditions in order; the first that fails is the reason."""
    if check.status != "ok":
        return Acceptance(accepted=False, reason=f"status_not_ok:{check.status}")
    if check.postings < 1:
        return Acceptance(accepted=False, reason="no_postings")
    if not names_match(proposed_name, check.reported_name):
        return Acceptance(accepted=False, reason="name_mismatch")
    if check.uk_postings < 1:
        return Acceptance(accepted=False, reason="no_uk_posting")
    return Acceptance(accepted=True, reason=ACCEPTED)
