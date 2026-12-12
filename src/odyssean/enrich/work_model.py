"""Work-model derivation (FR-24): structured vendor values beat text rules.

Structured inputs are Lever `workplaceType`, Ashby `workplaceType` and Ashby `isRemote`
(true means remote; false carries no information, since a hybrid role is also not remote).
Text rules read the title and location first and only the opening of the description, using
phrases rather than the bare word "remote" there (descriptions mention remote teams and
servers). When structured and text disagree, structured wins and the disagreement is kept in
provenance (AC-24).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final, Literal

from odyssean.domain.job import WorkModel

DESCRIPTION_SCAN_CHARS: Final = 2_000

_STRUCTURED: Final[tuple[tuple[WorkModel, re.Pattern[str]], ...]] = (
    (WorkModel.HYBRID, re.compile(r"hybrid", re.IGNORECASE)),
    (WorkModel.REMOTE, re.compile(r"remote|work\s*from\s*home|telecommut", re.IGNORECASE)),
    (
        WorkModel.ONSITE,
        re.compile(r"on[\s_-]*site|in[\s_-]*(?:office|person)|office", re.IGNORECASE),
    ),
)
_DAYS_IN_OFFICE = (
    r"\b[1-4]\s*days?\s*(?:a|per|each|/)\s*week\s*(?:in|at|from)\s*(?:the\s*)?(?:our\s*)?office"
    r"|\b[1-4]\s*days?\s*(?:in[\s-]*(?:the\s*)?office|on[\s-]*site)"
    r"|\bin\s+the\s+office\s*[1-4]\s*days?"
)
_REMOTE_WORD = r"\bremote(?:ly)?\b(?![\s-]*(?:sensing|control|access|desktop|server|monitoring))"
_TextRule = tuple[WorkModel, str, re.Pattern[str]]


def _rules(*specs: tuple[WorkModel, str, str]) -> tuple[_TextRule, ...]:
    return tuple(
        (model, name, re.compile(pattern, re.IGNORECASE)) for model, name, pattern in specs
    )


_ONSITE_PHRASE = (
    r"\b(?:no|not|non)[\s-]*remote\b|\boffice[\s-]*based\b|\bon[\s-]*-?site\b"
    r"|\bin[\s-]*(?:the[\s-]*)?office\b|\bin[\s-]*person\b"
)
# Title and location: the bare word is a strong signal.
_STRONG_RULES: Final = _rules(
    (WorkModel.HYBRID, "hybrid_word", r"\bhybrid\b"),
    (WorkModel.HYBRID, "days_in_office", _DAYS_IN_OFFICE),
    (WorkModel.ONSITE, "onsite_phrase", _ONSITE_PHRASE),
    (WorkModel.REMOTE, "remote_word", _REMOTE_WORD),
)
# Description: only phrases that describe the role itself.
_WEAK_RULES: Final = _rules(
    (WorkModel.HYBRID, "hybrid_word", r"\bhybrid\b"),
    (WorkModel.HYBRID, "days_in_office", _DAYS_IN_OFFICE),
    (WorkModel.ONSITE, "onsite_phrase", _ONSITE_PHRASE),
    (
        WorkModel.REMOTE,
        "remote_phrase",
        r"\bfully[\s-]*remote\b|\b100%\s*remote\b|\bremote[\s-]*first\b"
        r"|\bremote\s+(?:role|position|job|opportunity|working|work)\b"
        r"|\bwork(?:ing)?\s+(?:remotely|from\s+home)\b|\bthis\s+(?:role|position)\s+is\s+remote\b",
    ),
)


@dataclass(frozen=True)
class WorkModelResult:
    """The derived model, where it came from, and any structured/text disagreement."""

    work_model: WorkModel
    source: Literal["structured", "text", "none"]
    rule: str | None
    conflict: dict[str, str] | None = None

    def provenance(self) -> dict[str, Any]:
        """Per-field provenance entry (FR-27): value, source, rule and conflict if any."""
        entry: dict[str, Any] = {
            "value": self.work_model.value,
            "source": self.source,
            "rule": self.rule,
        }
        if self.conflict:
            entry["conflict"] = dict(self.conflict)
        return entry


def _structured(raw: str | None, is_remote: bool | None) -> tuple[WorkModel, str] | None:
    if raw:
        for model, pattern in _STRUCTURED:
            if pattern.search(raw):
                return model, "structured_workplace_type"
    return (WorkModel.REMOTE, "structured_is_remote") if is_remote else None


def _text(
    title: str | None, location: str | None, description: str | None
) -> tuple[WorkModel, str] | None:
    strong = " ".join(part for part in (title, location) if part)
    for model, name, pattern in _STRONG_RULES:
        if pattern.search(strong):
            return model, name
    opening = (description or "")[:DESCRIPTION_SCAN_CHARS]
    for model, name, pattern in _WEAK_RULES:
        if pattern.search(opening):
            return model, name
    return None


def derive_work_model(
    *,
    workplace_type_raw: str | None = None,
    is_remote: bool | None = None,
    title: str | None = None,
    location_raw: str | None = None,
    description: str | None = None,
) -> WorkModelResult:
    """Derive the work model; structured values win, and a differing text reading is recorded."""
    structured = _structured(workplace_type_raw, is_remote)
    text = _text(title, location_raw, description)
    if structured is not None:
        model, rule = structured
        conflict = None
        if text is not None and text[0] != model:
            conflict = {"text_value": text[0].value, "text_rule": text[1]}
        return WorkModelResult(model, "structured", rule, conflict)
    if text is not None:
        return WorkModelResult(text[0], "text", text[1])
    return WorkModelResult(WorkModel.UNKNOWN, "none", None)
