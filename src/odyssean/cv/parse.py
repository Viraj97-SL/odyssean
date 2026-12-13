"""Parse orchestrator (FR-3, C28): extracted text in, verified `CandidateProfile` out.

Order: drop protected lines (offsets preserved), split sections, read identity from the
preamble, run the rule extractors, map listed skills through the shared lexicon, then verify
every parsed field against the normalised text (C27). Nothing here imports an LLM; the optional
LLM proposer (C40) feeds the same verifier. The `ParseReport` carries counts, the language flag
and warnings, including a thin-profile warning when too little was found.
"""

from __future__ import annotations

import re
from typing import Final

from odyssean.cv.contact import LiftedContact, lift_contact_lines
from odyssean.cv.evidence import apply_evidence
from odyssean.cv.extractors import extract_education, extract_roles
from odyssean.cv.identity import extract_identity
from odyssean.cv.offsets import NormalisedText, normalise
from odyssean.cv.protected import ProtectedDrop, drop_protected
from odyssean.cv.sections import Section, SplitResult, split_sections
from odyssean.cv.skill_map import map_cv_skills
from odyssean.cv.verify import verify_profile
from odyssean.normalise.language import detect_language
from odyssean.privacy.injection import detect_injection
from odyssean.profile.models import (
    CandidateProfile,
    ParseReport,
    ProfileSkill,
    SourceSpan,
)

THIN_PROFILE_MIN_FIELDS: Final = 5
ENGLISH: Final = "en"
_BULLET: Final = re.compile(
    r"^\s*(?:[-*\u2022\u2023\u25e6\u2043\u2219\u25aa\u2013\u2014\u00b7])\s+"
)
_SKILL_SEPARATOR: Final = re.compile(r"[,;|•·]")
_MISSING_SECTION: Final = "no {kind} section was found"
_THIN: Final = (
    "thin profile: only {count} field(s) were extracted; check the CV text or add details"
)
_INSTRUCTION_LINES: Final = (
    "{count} skills line(s) looked like instructions to a model and were ignored"
)
_LANGUAGE: Final = (
    "the CV language looks like {code}, not English; parsing and matching are tuned for English"
)


def _skill_labels(text: str, section: Section) -> list[tuple[str, int, int]]:
    """Each listed skill label with its range in `text` (bullets and separators removed).

    A plain line right after a bulleted line that holds no separator continues that bullet (a
    skill that wrapped in a narrow column), so `Retrieval-augmented` + `generation` is one label.
    """
    found: list[tuple[str, int, int]] = []
    position = section.start
    after_bullet = False
    for raw in text[section.start : section.end].split("\n"):
        offset = len(raw) - len(_BULLET.sub("", raw, count=1))
        body = raw[offset:]
        label = body.strip()
        if after_bullet and not offset and label and not _SKILL_SEPARATOR.search(body) and found:
            begin = position + raw.index(label)
            first, start, _ = found[-1]
            found[-1] = (f"{first} {label}", start, begin + len(label))
            position += len(raw) + 1
            continue
        after_bullet = bool(offset) and not _SKILL_SEPARATOR.search(body)
        cursor = 0
        for part in _SKILL_SEPARATOR.split(body):
            label = part.strip()
            if label:
                begin = position + offset + cursor + part.index(label)
                found.append((label, begin, begin + len(label)))
            cursor += len(part) + 1
        position += len(raw) + 1
    return found


def _evidence(norm: NormalisedText, start: int, end: int) -> SourceSpan | None:
    first, last = norm.to_normalised(start), norm.to_normalised(end)
    if last <= first:
        return None
    return SourceSpan(start=first, end=last, quote=norm.text[first:last])


def _extract_skills(
    text: str, norm: NormalisedText, section: Section
) -> tuple[list[ProfileSkill], int]:
    """Skills of a section, plus how many lines were dropped as injected instructions (T-05)."""
    merged: dict[str, ProfileSkill] = {}
    ignored = 0
    for label, start, end in _skill_labels(text, section):
        if detect_injection(label):
            ignored += 1
            continue
        span = _evidence(norm, start, end)
        if span is None:
            continue
        for mapped in map_cv_skills([label]):
            key = mapped.skill.esco_uri or mapped.skill.label.casefold()
            known = merged.get(key)
            spans = [*(known.evidence if known else []), span]
            merged[key] = (known or mapped).model_copy(update={"evidence": spans})
    return list(merged.values()), ignored


def _summary(norm: NormalisedText, section: Section | None) -> str | None:
    if section is None:
        return None
    first, last = norm.to_normalised(section.start), norm.to_normalised(section.end)
    return norm.text[first:last].strip() or None


def _sections(split: SplitResult) -> dict[str, Section]:
    return {section.kind: section for section in split.sections}


def _count_fields(profile: CandidateProfile) -> int:
    return len(profile.roles) + len(profile.education) + len(profile.skills) + len(profile.projects)


def _prepare(text: str) -> tuple[ProtectedDrop, LiftedContact]:
    """Protected lines blanked, then contact lines outside the header blanked (offsets kept)."""
    protected = drop_protected(text)
    return protected, lift_contact_lines(protected.text, split_sections(protected.text).preamble)


def span_basis_text(text: str) -> str:
    """The text a profile's source spans index into: protected and stray contact lines dropped,
    then normalised."""
    return normalise(_prepare(text)[1].text).text


def parse_cv_text(
    text: str,
    *,
    source_file_hash: str,
    parse_method: str,
    page_count: int | None = None,
    profile_id: str | None = None,
) -> CandidateProfile:
    """Deterministic parse of extracted CV text into a verified profile (no LLM)."""
    protected, lifted = _prepare(text)
    clean = lifted.text
    norm = normalise(clean)
    split = split_sections(clean)
    sections = _sections(split)
    warnings: list[str] = []
    roles = education = None
    if (section := sections.get("experience")) is not None:
        roles = extract_roles(clean, norm, section)
        warnings += roles.warnings
    if (section := sections.get("education")) is not None:
        education = extract_education(clean, norm, section)
        warnings += education.warnings
    warnings += [
        _MISSING_SECTION.format(kind=k) for k in ("experience", "skills") if k not in sections
    ]
    skills: list[ProfileSkill] = []
    if "skills" in sections:
        skills, ignored = _extract_skills(clean, norm, sections["skills"])
        if ignored:
            warnings.append(_INSTRUCTION_LINES.format(count=ignored))
    language = detect_language(norm.text)
    if language is not None and language != ENGLISH:
        warnings.append(_LANGUAGE.format(code=language))
    profile = CandidateProfile(
        profile_id=profile_id or f"profile_{source_file_hash[:16]}",
        parse_method=parse_method,
        source_file_hash=source_file_hash,
        identity=extract_identity(clean, split.preamble, lifted.lines),
        summary=_summary(norm, sections.get("summary")),
        roles=roles.items if roles else [],
        education=education.items if education else [],
        skills=skills,
        parse_report=ParseReport(
            fields_extracted=len(roles.items if roles else [])
            + len(education.items if education else [])
            + len(skills),
            protected_dropped=sum(protected.counts.values()) + len(split.dropped),
            page_count=page_count,
            char_count=len(norm.text),
            language=language,
            warnings=warnings,
        ),
    )
    return _finalise(_with_evidence(verify_profile(profile, norm)))


def _with_evidence(profile: CandidateProfile) -> CandidateProfile:
    """Upgrade listed skills that role or project text backs up (after span verification, so the
    role spans added as evidence are not tested against the skill label)."""
    skills = apply_evidence(profile.skills, profile.roles, profile.projects)
    return profile.model_copy(update={"skills": skills})


def _finalise(profile: CandidateProfile) -> CandidateProfile:
    """Add the thin-profile warning, judged on the fields that survived verification."""
    count = _count_fields(profile)
    if count >= THIN_PROFILE_MIN_FIELDS:
        return profile
    report = profile.parse_report
    warnings = [*report.warnings, _THIN.format(count=count)]
    return profile.model_copy(
        update={"parse_report": report.model_copy(update={"warnings": warnings})}
    )
