"""Shared field-to-profile-key rule library (FR-11, A31).

One rule table serves every ATS adapter. For each field it gathers evidence from the
`autocomplete` token, the visible or `aria-label` text, and the `name` and `id` attributes, scores
each candidate profile key, and hands the scores to `assign` (A30), which makes the global
one-to-one choice and leaves ties unmapped. Every mapping records the winning rule id and its
confidence.

Conservative by design: labels must match as a whole phrase (after dropping `(...)` asides, the
required marker and filler such as "your"), so "Referee email" or "Company name" match nothing.
Repeated blocks (`employment[0][company]`) are skipped, control kinds that cannot hold the value
are skipped, and the sensitive keys of A32 (right to work, sponsorship, notice period, salary) are
deliberately absent: they are never inferred by rule here. Page text is untrusted: it can only
select a profile key, never supply a value.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from atalanta.apply.mapping.assign import Mapped, Scores, assign
from atalanta.apply.models import FieldKind
from atalanta.apply.schema.refusal import normalise_label

AUTOCOMPLETE_SCORE: Final = 0.95
LABEL_SCORE: Final = 0.9
ARIA_SCORE: Final = 0.85
NAME_SCORE: Final = 0.8
WEAK_SCORE: Final = 0.6
FILE_CV: Final = "file:cv"
FILE_COVER_LETTER: Final = "file:cover_letter"

_TEXTUAL: Final[frozenset[FieldKind]] = frozenset({"text", "select", "other"})
_ASIDE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_FILLER = re.compile(r"\b(?:your|please|enter|the)\b")
_SYSTEM_PREFIX = re.compile(r"^_?systemfield_")
_SEGMENT = re.compile(r"\[([^\]]*)\]")
_NOISE_SEGMENT = re.compile(r"^(?:\d+|field\d*|[0-9a-f]{4})$")


@dataclass(frozen=True)
class Rule:
    """Evidence patterns for one profile key (all matched on normalised, whole text)."""

    key: str
    labels: tuple[str, ...]
    names: tuple[str, ...] = ()
    autocomplete: tuple[str, ...] = ()
    kinds: frozenset[FieldKind] = _TEXTUAL
    weak_labels: tuple[str, ...] = ()  # lower confidence (generic words such as "location")


RULES: Final[tuple[Rule, ...]] = (
    Rule(
        "first_name",
        (r"first name", r"given name", r"forename"),
        (r"first name", r"given name", r"fname", r"forename"),
        ("given-name",),
    ),
    Rule(
        "last_name",
        (r"last name", r"surname", r"family name"),
        (r"last name", r"family name", r"surname", r"lname"),
        ("family-name",),
    ),
    Rule(
        "full_name",
        (r"(?:full |legal )?name", r"full legal name"),
        (r"name", r"full name", r"fullname"),
        ("name",),
    ),
    Rule(
        "email",
        (r"e ?mail(?: address)?", r"email address"),
        (r"email", r"e mail", r"email address"),
        ("email",),
        frozenset({"email", "text"}),
    ),
    Rule(
        "phone",
        (r"phone(?: number)?", r"(?:mobile|telephone|contact)(?: phone)?(?: number)?"),
        (r"phone", r"phone number", r"tel", r"telephone", r"mobile"),
        ("tel",),
        frozenset({"tel", "text"}),
    ),
    Rule(
        "city",
        (r"(?:current )?(?:city|town)(?: of residence)?", r"city town"),
        (r"city", r"town"),
        ("address-level2",),
        weak_labels=(r"(?:current )?location",),
    ),
    Rule("country", (r"country(?: of residence)?",), (r"country",), ("country-name", "country")),
    Rule(
        "linkedin_url",
        (r"linkedin(?: profile| url)?",),
        (r"linkedin", r"linkedin url", r"linkedin profile"),
        kinds=frozenset({"url", "text"}),
    ),
    Rule(
        "github_url",
        (r"github(?: profile| url)?",),
        (r"github", r"github url", r"github profile"),
        kinds=frozenset({"url", "text"}),
    ),
    Rule(
        "portfolio_url",
        (r"portfolio(?: url| link| website)?", r"(?:personal )?website", r"personal site"),
        (r"portfolio", r"portfolio url", r"website", r"personal website"),
        ("url",),
        frozenset({"url", "text"}),
    ),
    Rule(
        "current_employer",
        (r"current (?:company|employer|organi[sz]ation)", r"(?:company|employer)"),
        (r"current company", r"current employer", r"org", r"organi[sz]ation", r"employer"),
        ("organization",),
    ),
    Rule(
        "current_title",
        (r"current (?:job |role )?title", r"(?:job|role) title", r"current role"),
        (r"current title", r"job title", r"current job title", r"title"),
        ("organization-title",),
    ),
    Rule(
        "years_experience",
        (r"(?:total )?years of (?:professional |relevant |work )?experience",),
        (r"years experience", r"years exp", r"experience years"),
    ),
    Rule(
        "availability_date",
        (r"(?:earliest |preferred )?(?:start|available) date", r"available from"),
        (r"available from", r"availability date", r"start date", r"earliest start"),
        kinds=frozenset({"date", "text"}),
    ),
    Rule(
        "highest_education_level",
        (r"highest (?:level of education|qualification|education(?: level)?|degree)",),
        (r"highest education", r"education level", r"degree lvl", r"highest qualification"),
    ),
)

_FILE_RULES: Final[tuple[Rule, ...]] = (
    Rule(
        FILE_CV,
        (r"(?:resume|cv|curriculum vitae)(?: cv| resume)?(?: upload| file)?",),
        (r"resume", r"cv", r"resume file", r"cv file"),
        kinds=frozenset({"file"}),
    ),
    Rule(
        FILE_COVER_LETTER,
        (r"cover letter(?: file| upload)?",),
        (r"cover letter", r"cover letter file", r"cover"),
        kinds=frozenset({"file"}),
    ),
)
_ALL_RULES: Final = (*RULES, *_FILE_RULES)


@dataclass(frozen=True)
class FieldEvidence:
    """What the rules may look at for one field (page-controlled, so untrusted)."""

    field_id: str
    label: str = ""
    name: str = ""
    kind: FieldKind = "text"
    element_id: str = ""
    aria_label: str = ""
    autocomplete: str = ""


@dataclass(frozen=True)
class MappedField:
    """The mapping outcome for one field: key, confidence and rule id, or a reason."""

    field_id: str
    key: str | None
    confidence: float | None
    rule_id: str | None
    reason: str | None = None


def _clean(text: str) -> str:
    """Normalise a label: drop asides, filler and the required marker, fold and trim."""
    text = _ASIDE.sub(" ", text)
    return " ".join(_FILLER.sub(" ", normalise_label(text)).split())


def _matches(patterns: Sequence[str], text: str) -> bool:
    return bool(text) and any(re.fullmatch(p, text) for p in patterns)


def _name_text(raw: str) -> str | None:
    """The meaningful tail of a form-control name, or None for repeated blocks (`a[0][b]`)."""
    segments = _SEGMENT.findall(raw)
    if any(s.isdigit() for s in segments):
        return None
    tail = [s for s in segments if not _NOISE_SEGMENT.match(s.casefold())]
    base = _SYSTEM_PREFIX.sub("", raw.split("[", 1)[0]) if not tail else tail[-1]
    if base in {"job_application", "cards", "urls", "eeo", "consent"} and not tail:
        return ""
    return _clean(base.removesuffix("[]"))


def _autocomplete_hits(rule: Rule, tokens: Sequence[str]) -> str | None:
    return next((t for t in tokens if t in rule.autocomplete), None)


def _best_for_rule(rule: Rule, ev: FieldEvidence) -> tuple[float, str] | None:
    """The strongest evidence for one rule on one field as (score, rule id), or None."""
    if ev.kind not in rule.kinds:
        return None
    tokens = ev.autocomplete.casefold().split()
    if (token := _autocomplete_hits(rule, tokens)) is not None:
        return AUTOCOMPLETE_SCORE, f"autocomplete:{token}"
    label, aria = _clean(ev.label), _clean(ev.aria_label)
    name = _name_text(ev.name)
    element_id = _name_text(ev.element_id)
    if _matches(rule.labels, label):
        return LABEL_SCORE, f"label:{rule.key}"
    if _matches(rule.labels, aria):
        return ARIA_SCORE, f"aria:{rule.key}"
    if _matches(rule.weak_labels, label) or _matches(rule.weak_labels, aria):
        return WEAK_SCORE, f"label_weak:{rule.key}"
    for text in (name, element_id):
        if text and _matches(rule.names, text):
            return NAME_SCORE, f"name:{rule.key}"
    return None


def score_field(ev: FieldEvidence) -> dict[str, tuple[float, str]]:
    """Candidate profile keys for one field: key -> (score, rule id)."""
    if _name_text(ev.name) is None:  # repeated block: not a scalar profile field
        return {}
    hits = {r.key: hit for r in _ALL_RULES if (hit := _best_for_rule(r, ev)) is not None}
    return hits


def map_fields(fields: Sequence[FieldEvidence]) -> dict[str, MappedField]:
    """Map a whole form one-to-one; ambiguous, weak and rule-less fields come back unmapped."""
    evidence = {ev.field_id: score_field(ev) for ev in fields}
    scores: Scores = {fid: {k: s for k, (s, _) in hits.items()} for fid, hits in evidence.items()}
    chosen: dict[str, Mapped] = assign(scores)
    result: dict[str, MappedField] = {}
    for fid, mapped in chosen.items():
        if mapped.key is None:
            result[fid] = MappedField(fid, None, None, None, mapped.reason)
        else:
            rule_id = evidence[fid][mapped.key][1]
            result[fid] = MappedField(fid, mapped.key, mapped.score, rule_id)
    return result
