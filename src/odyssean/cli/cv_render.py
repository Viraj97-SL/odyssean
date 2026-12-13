"""Plain-text rendering of a profile and its parse report for the terminal."""

from __future__ import annotations

from odyssean.profile.models import CandidateProfile, ParseReport


def render_report(report: ParseReport) -> str:
    lines = [
        f"fields extracted: {report.fields_extracted}",
        f"unverified dropped: {report.unverified_dropped}",
        f"protected content dropped: {report.protected_dropped}",
        f"pages: {report.page_count if report.page_count is not None else 'unknown'}",
        f"language: {report.language or 'unknown'}",
    ]
    lines += [f"warning: {w}" for w in report.warnings]
    return "\n".join(lines)


def render_profile(profile: CandidateProfile) -> str:
    prefs = profile.preferences
    lines = [f"Parse method: {profile.parse_method}"]
    if profile.identity.name:
        lines.append(f"Name: {profile.identity.name}")
    lines.append("Roles:")
    lines += [
        f"  [{i}] {r.title} at {r.employer} ({r.start} to {r.end or 'present'}) [{r.provenance}]"
        for i, r in enumerate(profile.roles)
    ]
    lines.append("Education:")
    lines += [
        f"  [{i}] {e.degree or 'study'} at {e.institution} [{e.provenance}]"
        for i, e in enumerate(profile.education)
    ]
    lines.append(f"Skills: {', '.join(s.skill.label for s in profile.skills) or 'none'}")
    lines.append(
        f"Preferences: locations={prefs.locations or 'any'}, "
        f"salary floor={prefs.salary_floor_gbp}, work models={[str(m) for m in prefs.work_models]}"
    )
    return "\n".join(lines)
