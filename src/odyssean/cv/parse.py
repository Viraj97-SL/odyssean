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

from odyssean.cv.cleanup import blank_noise
from odyssean.cv.columns import unfold_columns
from odyssean.cv.contact import LiftedContact, lift_contact_lines
from odyssean.cv.evidence import apply_evidence
from odyssean.cv.extractors import Extraction, extract_education, extract_roles
from odyssean.cv.identity import extract_identity
from odyssean.cv.offsets import NormalisedText, normalise
from odyssean.cv.protected import ProtectedDrop, drop_protected
from odyssean.cv.sections import Section, SectionKind, SplitResult, split_sections
from odyssean.cv.skill_cells import has_separator, split_cells
from odyssean.cv.skill_map import map_cv_skills
from odyssean.cv.verify import verify_profile
from odyssean.normalise.language import detect_language
from odyssean.privacy.injection import detect_injection
from odyssean.profile.models import (
    CandidateProfile,
    Education,
    ParseReport,
    ProfileSkill,
    Role,
    SourceSpan,
)

THIN_PROFILE_MIN_FIELDS: Final = 5
ENGLISH: Final = "en"
_BULLET: Final = re.compile(
    r"^\s*(?:[-*\u2022\u2023\u25e6\u2043\u2219\u25aa\u2013\u2014\u00b7])\s+"
)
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


def _bullet_width(raw: str) -> int:
    return len(raw) - len(_BULLET.sub("", raw, count=1))


def _is_group_label(raws: list[str], index: int) -> bool:
    """A capitalised plain line above a bulleted line: the label of a group of skills
    (`Programming` over `- Python`), not a skill and not the rest of a wrapped bullet."""
    raw = raws[index]
    label = raw.strip()
    if not label or _bullet_width(raw) or has_separator(label) or not label[0].isupper():
        return False
    following = next((line for line in raws[index + 1 :] if line.strip()), "")
    return bool(_bullet_width(following))


def _skill_labels(text: str, section: Section) -> list[tuple[str, int, int]]:
    """Each listed skill label with its range in `text` (bullets, separators, levels and group
    labels removed; see `cv.skill_cells`).

    A plain line right after a bulleted line that holds no separator continues that bullet (a
    skill that wrapped in a narrow column), so `Retrieval-augmented` + `generation` is one label.
    """
    found: list[tuple[str, int, int]] = []
    position = section.start
    after_bullet = False
    raws = text[section.start : section.end].split("\n")
    for index, raw in enumerate(raws):
        offset = _bullet_width(raw)
        body = raw[offset:]
        label = body.strip()
        if _is_group_label(raws, index):
            after_bullet = False
        elif after_bullet and not offset and label and not has_separator(label) and found:
            begin = position + raw.index(label)
            first, start, _ = found[-1]
            found[-1] = (f"{first} {label}", start, begin + len(label))
        else:
            after_bullet = bool(offset) and not has_separator(label)
            for cell, at in split_cells(body):
                begin = position + offset + at
                found.append((cell, begin, begin + len(cell)))
        position += len(raw) + 1
    return found


def _evidence(norm: NormalisedText, start: int, end: int) -> SourceSpan | None:
    first, last = norm.to_normalised(start), norm.to_normalised(end)
    if last <= first:
        return None
    return SourceSpan(start=first, end=last, quote=norm.text[first:last])


def _extract_skills(
    text: str, norm: NormalisedText, sections: list[Section]
) -> tuple[list[ProfileSkill], int]:
    """Skills of every skills section, plus how many lines were dropped as injected
    instructions (T-05)."""
    merged: dict[str, ProfileSkill] = {}
    ignored = 0
    labels = [found for section in sections for found in _skill_labels(text, section)]
    for label, start, end in labels:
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


def _sections(split: SplitResult, kind: SectionKind) -> list[Section]:
    """Every section of a kind, in reading order (`Education` and a later `Qualifications`)."""
    return [section for section in split.sections if section.kind == kind]


def _roles(text: str, norm: NormalisedText, sections: list[Section]) -> Extraction[Role]:
    found = [extract_roles(text, norm, section) for section in sections]
    return Extraction(
        [item for part in found for item in part.items],
        [warning for part in found for warning in part.warnings],
    )


def _education(text: str, norm: NormalisedText, sections: list[Section]) -> Extraction[Education]:
    found = [extract_education(text, norm, section) for section in sections]
    return Extraction(
        [item for part in found for item in part.items],
        [warning for part in found for warning in part.warnings],
    )


def _count_fields(profile: CandidateProfile) -> int:
    return len(profile.roles) + len(profile.education) + len(profile.skills) + len(profile.projects)


def _prepare(text: str) -> tuple[ProtectedDrop, LiftedContact]:
    """Side-by-side columns unfolded, then protected lines, rules and contact lines outside the
    header blanked (blanking keeps every offset of the unfolded text)."""
    protected = drop_protected(unfold_columns(text))
    clean = blank_noise(protected.text)
    return protected, lift_contact_lines(clean, split_sections(clean).preamble)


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
    roles = _roles(clean, norm, _sections(split, "experience"))
    education = _education(clean, norm, _sections(split, "education"))
    skill_sections = _sections(split, "skills")
    warnings = [*roles.warnings, *education.warnings]
    warnings += [_MISSING_SECTION.format(kind="experience")] * (not _sections(split, "experience"))
    warnings += [_MISSING_SECTION.format(kind="skills")] * (not skill_sections)
    skills, ignored = _extract_skills(clean, norm, skill_sections)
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
        summary=_summary(norm, next(iter(_sections(split, "summary")), None)),
        roles=roles.items,
        education=education.items,
        skills=skills,
        parse_report=ParseReport(
            fields_extracted=len(roles.items) + len(education.items) + len(skills),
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
