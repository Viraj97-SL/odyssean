"""Plain-text rendering for the `match` commands. No CV text is printed, only job text."""

from __future__ import annotations

from odyssean.explain.explanation import Claim
from odyssean.match.run import MatchOutcome
from odyssean.services.match import MatchExplanation, MatchListing

_ALIGN_MARK = {"aligned": "+", "not_aligned": "-", "unknown": "?"}


def render_run(outcome: MatchOutcome) -> str:
    lines = [f"run {outcome.run_id}: {outcome.status}, {len(outcome.matches)} match(es)"]
    if outcome.message:
        lines.append(outcome.message)
    reasons = outcome.matches[0].detail.get("degraded_reasons", []) if outcome.matches else []
    lines += [f"degraded: {reason}" for reason in reasons]
    return "\n".join(lines)


def render_listing(listing: MatchListing) -> str:
    if listing.run_id is None:
        return "no match run yet; start one with `odyssean match run`."
    if not listing.entries:
        return "no matches to show."
    lines = []
    for entry in listing.entries:
        match = entry.match
        job = entry.job
        title = f"{job.title} at {job.company_name}" if job else "(job no longer stored)"
        mark = f" [{match.mark}]" if match.mark else ""
        lines.append(f"{match.rank:>3}. {match.score:.3f}  {match.job_id}  {title}{mark}")
    return "\n".join(lines)


def _claim_line(claim: Claim) -> str:
    where = claim.job_evidence.quote if claim.job_evidence else "no quote"
    return f'  {claim.text} (posting: "{where}")'


def render_explanation(result: MatchExplanation) -> str:
    job = result.job
    lines = [f"{job.title} at {job.company_name} ({job.job_id})", "", "Matched skills:"]
    lines += [_claim_line(c) for c in result.explanation.matched_skills] or ["  none"]
    lines += ["", "Fit with your filters:"]
    lines += [
        f"  [{_ALIGN_MARK[a.status]}] {a.dimension}: {a.detail}"
        for a in result.explanation.alignment
    ]
    lines += ["", "Gaps (not evidenced in your CV):"]
    lines += [
        f"  {g.label} [{g.severity}; {g.esco_id}]"
        + (f' (posting: "{g.job_evidence.quote}")' if g.job_evidence else "")
        for g in result.gaps
    ] or ["  none"]
    if result.dropped:
        lines += ["", f"{result.dropped} claim(s) failed the faithfulness check and were left out."]
    if result.rephrase_status is not None:
        lines += ["", _rephrase_line(result)]
    return "\n".join(lines)


def _rephrase_line(result: MatchExplanation) -> str:
    if result.rephrase_status == "ok":
        return (
            "LLM rephrase: ok (wording only; spans, skills and statuses come from the structure)."
        )
    return (
        f"LLM rephrase: {result.rephrase_status} ({result.rephrase_reason}); structured text shown."
    )
