"""The deterministic numeric checker for analyst drafts (FR-43, FR-44, T-63).

A draft passes only when, for every claim: each cited reference id was returned by a tool in this
run and is not a suppressed cell; every number in the text equals a figure of a cited reference
under the policy in `numbers.py`; every direction word agrees with the sign of a cited difference;
and no number sits in a sentence that names a suppressed cell. No model is involved.

Direction policy: up words (rose, up, higher, increased...) need every cited difference to be
positive; down words need negative; flat words need exactly zero (a change shown as 0.4% is not
flat). One claim may not mix up and down words. A direction word with no cited difference fails:
the model has to cite the `compare_weeks` or `calc` result it relies on. Idioms such as "made up
12% of roles" and "broken down by" are not direction words.
"""

from __future__ import annotations

import re
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from odyssean.agents.analyst.draft import AnalystDraft, Claim
from odyssean.agents.analyst.ledger import Ledger, Quantity
from odyssean.agents.analyst.numbers import extract_numbers, matches

ViolationCode = Literal[
    "unknown_ref",
    "suppressed_ref",
    "suppressed_label",
    "uncited",
    "not_tool_sourced",
    "direction_mismatch",
    "direction_unsupported",
    "mixed_directions",
]
# "made up 12% of roles", "set up", "broken down by" are idioms, not direction words.
_NOT_AFTER_UP: Final = r"(?<!made )(?<!make )(?<!makes )(?<!making )(?<!set )(?<!add )(?<!sum )"
_NOT_AFTER_DOWN: Final = r"(?<!broken )(?<!break )(?<!breaks )(?<!breaking )"
_UP: Final = re.compile(
    r"\b(?:rose|risen|rise|rises|rising|" + _NOT_AFTER_UP + r"up(?!\s+to\b)"
    r"|increased?|increases|increasing|grew|grown|growing|growth|higher|climbed|climbing"
    r"|gained|surged|jumped)\b",
    re.IGNORECASE,
)
_DOWN: Final = re.compile(
    r"\b(?:fell|fallen|falls|falling|" + _NOT_AFTER_DOWN + r"down|decreased?|decreases"
    r"|decreasing|dropped|drops|declined?|declining|lower|slipped|shrank|shrunk|dipped)\b",
    re.IGNORECASE,
)
_FLAT: Final = re.compile(
    r"\b(?:flat|unchanged|steady|stable|level|static|(?:no|little) change)\b", re.IGNORECASE
)
_SENTENCE: Final = re.compile(r"(?<=[.!?])\s+")


class Violation(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: ViolationCode
    paragraph: int
    claim: int
    detail: str


class CheckReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    passed: bool
    violations: list[Violation]
    claims: int
    numbers_checked: int
    claims_with_violations: int

    @property
    def unsupported_claim_rate(self) -> float:
        return self.claims_with_violations / self.claims if self.claims else 0.0


def _sign_class(quantity: Quantity) -> Literal["up", "down", "flat"]:
    if quantity.number == 0:
        return "flat"
    return "up" if quantity.number > 0 else "down"


def _eligible(claim: Claim, ledger: Ledger) -> tuple[list[Quantity], list[tuple[str, str]]]:
    """Figures the claim may rely on, and the reference problems found."""
    figures: list[Quantity] = []
    problems: list[tuple[str, str]] = []
    for ref in claim.refs:
        if ref in ledger.suppressed_refs:
            problems.append(("suppressed_ref", ref))
            continue
        found = ledger.figures(ref)
        if found is None:
            problems.append(("unknown_ref", ref))
        else:
            figures.extend(found)
    return figures, problems


def _number_problems(
    claim: Claim, figures: list[Quantity], ledger: Ledger
) -> list[tuple[str, str]]:
    problems: list[tuple[str, str]] = []
    for token in extract_numbers(claim.text):
        if any(matches(token, q) for q in figures):
            continue
        elsewhere = any(matches(token, q) for q in ledger.all_figures())
        problems.append(("uncited" if elsewhere else "not_tool_sourced", token.text))
    return problems


def _direction_problems(claim: Claim, figures: list[Quantity]) -> list[tuple[str, str]]:
    wanted = {
        name
        for name, pattern in (("up", _UP), ("down", _DOWN), ("flat", _FLAT))
        if pattern.search(claim.text)
    }
    if not wanted:
        return []
    if len(wanted) > 1:
        return [("mixed_directions", "/".join(sorted(wanted)))]
    changes = [q for q in figures if q.change]
    if not changes:
        return [("direction_unsupported", next(iter(wanted)))]
    word = next(iter(wanted))
    if all(_sign_class(q) == word for q in changes):
        return []
    return [("direction_mismatch", word)]


def _label_pattern(label: str) -> re.Pattern[str]:
    """The label as prose: `_`, `-` and spaces interchangeable, an optional plural `s`."""
    words = [re.escape(word) for word in re.split(r"[\s_\-]+", label) if word]
    return re.compile(rf"(?<!\w){r'[\s_-]+'.join(words)}(?:e?s)?(?!\w)")


def _label_problems(claim: Claim, ledger: Ledger) -> list[tuple[str, str]]:
    """A number in a sentence that names a suppressed cell is a figure for that cell (FR-44)."""
    problems: list[tuple[str, str]] = []
    for sentence in _SENTENCE.split(claim.text):
        if not extract_numbers(sentence):
            continue
        folded = sentence.casefold()
        for label in sorted(ledger.suppressed_labels):
            if _label_pattern(label).search(folded):
                problems.append(("suppressed_label", label))
    return problems


def check_claim(claim: Claim, ledger: Ledger) -> list[tuple[str, str]]:
    """The (code, detail) problems of one claim; empty when it is faithful."""
    figures, problems = _eligible(claim, ledger)
    problems += _number_problems(claim, figures, ledger)
    problems += _direction_problems(claim, figures)
    problems += _label_problems(claim, ledger)
    return problems


def check_draft(draft: AnalystDraft, ledger: Ledger) -> CheckReport:
    """Check every claim against the figures the run's tools returned."""
    violations: list[Violation] = []
    claims = bad_claims = numbers = 0
    for p_index, paragraph in enumerate(draft.paragraphs):
        for c_index, claim in enumerate(paragraph.claims):
            claims += 1
            numbers += len(extract_numbers(claim.text))
            found = check_claim(claim, ledger)
            bad_claims += bool(found)
            violations.extend(
                Violation(code=code, paragraph=p_index, claim=c_index, detail=detail)
                for code, detail in found
            )
    return CheckReport(
        passed=not violations,
        violations=violations,
        claims=claims,
        numbers_checked=numbers,
        claims_with_violations=bad_claims,
    )
