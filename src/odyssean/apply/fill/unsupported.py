"""Unsupported-form detection (A42; FR-14, FR-33; NFR-3; T-06).

Layout drift ends the flow instead of guessing. After the page loads (and again after a fill, for
fields that appear conditionally) `assess_snapshot` / `assess_rescan` decide, from the fixed DOM
snapshot and a few fixed phrases, whether this is a form the adapter can handle:

- `job_closed`: the page says the position is closed (fixed phrases only);
- `unsupported_form` with a reason code: a login wall (a visible password control or a "sign in to
  apply" page), an unknown structure (no recognisable form controls, or a truncated snapshot),
  required fields unmapped above the threshold (default 30%), or newly revealed required fields
  that the mapping rules do not recognise.

Nothing here reads page text beyond matching fixed phrases, and no page text is copied into a
reason: reasons are codes from this module. There is no LLM and no browser agent in this path; the
only output is a `Verdict` and, through `stop_unsupported`, a stop of the flow, a halted monitor
(so no further fill is attempted) and the user's own apply link for manual completion.

A required free-text question (textarea) or a sensitive-category field does not count as
unmapped: those have their own paths (drafting under the cost caps, and user facts) and normally
end as `needs_user`, which is not layout drift.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from odyssean.apply.fill.botwall import BotWall, BotWallMonitor
from odyssean.apply.fill.facts import facts_from_snapshot
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import ApplyFlow
from odyssean.apply.guard import Action, ActionGuard
from odyssean.apply.mapping.rules import FieldEvidence, map_fields
from odyssean.apply.mapping.sensitive import classify_sensitive
from odyssean.apply.models import FieldKind, FormField
from odyssean.apply.schema.dom_snapshot import (
    DomSnapshot,
    LogicalField,
    SnapshotField,
    take_snapshot,
)
from odyssean.apply.schema.refusal import classify_field, normalise_label

DEFAULT_UNMAPPED_THRESHOLD: Final = 0.30
CLOSED_PHRASES: Final = (
    "no longer accepting applications",
    "position has been filled",
    "position is closed",
    "position closed",
    "job is closed",
    "job has been closed",
    "posting has expired",
    "this job has expired",
    "applications are closed",
)
LOGIN_PHRASES: Final = (
    "sign in to apply",
    "log in to apply",
    "login to apply",
    "sign in to continue",
    "create an account to apply",
)
_KIND_FOR_EVIDENCE: Final[Mapping[str, FieldKind]] = {
    "number": "text",
    "checkbox_group": "multiselect",
    "password": "other",
    "hidden": "other",
}
_UNREADABLE_KINDS: Final = frozenset({"other", "password", "hidden"})
_REASON_CLOSED: Final = "job_closed"
_REASON_LOGIN: Final = "login_wall"
_REASON_UNKNOWN: Final = "unknown_structure"
_REASON_UNMAPPED: Final = "required_unmapped"
_REASON_CONDITIONAL: Final = "conditional_fields_unrecognised"


@dataclass(frozen=True)
class Verdict:
    """Why the form is not supported: the terminal state and a fixed reason code."""

    state: State
    reason: str


@dataclass(frozen=True)
class ManualFallback:
    """What the user is told: the state reached and the apply link to proceed by hand."""

    state: State
    reason: str
    apply_url: str


def _has_phrase(text: str, phrases: Sequence[str]) -> bool:
    haystack = normalise_label(text)
    return any(normalise_label(p) in haystack for p in phrases)


def assess_text(title: str, text: str) -> Verdict | None:
    """Closed-posting and login-wall pages, recognised by fixed phrases only."""
    combined = f"{title}\n{text}"
    if _has_phrase(combined, CLOSED_PHRASES):
        return Verdict(State.JOB_CLOSED, _REASON_CLOSED)
    if _has_phrase(combined, LOGIN_PHRASES):
        return Verdict(State.UNSUPPORTED_FORM, _REASON_LOGIN)
    return None


def _field_kind(kind: str) -> FieldKind:
    return _KIND_FOR_EVIDENCE.get(kind) or cast(FieldKind, kind)


def _logical_key(logical: LogicalField) -> str:
    return logical.name or f"#{logical.element_indexes[0]}"


def _evidence(logical: LogicalField, snapshot: DomSnapshot) -> tuple[FieldEvidence, FormField]:
    first = next(f for f in snapshot.fields if f.index == logical.element_indexes[0])
    kind = _field_kind(logical.kind)
    evidence = FieldEvidence(
        field_id=_logical_key(logical),
        label=logical.label,
        name=logical.name,
        kind=kind,
        element_id=first.id,
        aria_label=first.aria_label,
        autocomplete=first.autocomplete,
    )
    form_field = FormField(
        field_id=evidence.field_id,
        label=logical.label,
        kind=kind,
        required=logical.required,
    )
    return evidence, form_field


def _recognisable(logical: LogicalField) -> bool:
    return logical.visible and logical.kind not in _UNREADABLE_KINDS


def _is_refused(logical: LogicalField, snapshot: DomSnapshot) -> bool:
    members: list[SnapshotField] = [
        f for f in snapshot.fields if f.index in logical.element_indexes
    ]
    return any(classify_field(facts_from_snapshot(m)) is not None for m in members)


def unmapped_required_fraction(snapshot: DomSnapshot, only: frozenset[str] | None = None) -> float:
    """Share of the counted required fields that no rule maps (0 when none are counted)."""
    pairs = [
        _evidence(logical, snapshot)
        for logical in snapshot.logical_fields()
        if _recognisable(logical) and not _is_refused(logical, snapshot)
    ]
    mapped = map_fields([evidence for evidence, _ in pairs])
    counted = [
        form_field.field_id
        for _, form_field in pairs
        if form_field.required
        and form_field.kind != "textarea"
        and classify_sensitive(form_field) is None
        and (only is None or form_field.field_id in only)
    ]
    if not counted:
        return 0.0
    return sum(1 for fid in counted if mapped[fid].key is None) / len(counted)


def _has_login_control(snapshot: DomSnapshot) -> bool:
    return any(f.type == "password" and f.visible for f in snapshot.fields)


def assess_snapshot(
    snapshot: DomSnapshot,
    *,
    title: str = "",
    text: str = "",
    threshold: float = DEFAULT_UNMAPPED_THRESHOLD,
) -> Verdict | None:
    """The verdict for a freshly loaded page, or None when the form is supported."""
    from_text = assess_text(title, text)
    if from_text is not None:
        return from_text
    if _has_login_control(snapshot):
        return Verdict(State.UNSUPPORTED_FORM, _REASON_LOGIN)
    if snapshot.truncated or not any(_recognisable(f) for f in snapshot.logical_fields()):
        return Verdict(State.UNSUPPORTED_FORM, _REASON_UNKNOWN)
    if unmapped_required_fraction(snapshot) > threshold:
        return Verdict(State.UNSUPPORTED_FORM, _REASON_UNMAPPED)
    return None


def assess_rescan(
    before: DomSnapshot,
    after: DomSnapshot,
    *,
    threshold: float = DEFAULT_UNMAPPED_THRESHOLD,
) -> Verdict | None:
    """After a fill: fields that appeared must be recognised, or the flow stops (FR-14)."""
    if after.truncated or _has_login_control(after):
        return Verdict(State.UNSUPPORTED_FORM, _REASON_CONDITIONAL)
    known = {_logical_key(f) for f in before.logical_fields()}
    new = frozenset(
        _logical_key(f)
        for f in after.logical_fields()
        if _recognisable(f) and _logical_key(f) not in known
    )
    if not new:
        return None
    if unmapped_required_fraction(after, new) > threshold:
        return Verdict(State.UNSUPPORTED_FORM, _REASON_CONDITIONAL)
    return None


def inspect_page(
    page: Any,
    guard: ActionGuard,
    *,
    status: int | None = None,
    threshold: float = DEFAULT_UNMAPPED_THRESHOLD,
) -> Verdict | None:
    """Read the loaded page through the guard (reads only) and assess it."""
    guard.authorize(Action("read"))
    title = str(page.title())
    text = str(page.inner_text("body"))
    return assess_snapshot(take_snapshot(page, guard), title=title, text=text, threshold=threshold)


def stop_unsupported(
    flow: ApplyFlow,
    application_id: str,
    verdict: Verdict,
    *,
    apply_url: str,
    monitor: BotWallMonitor | None = None,
) -> ManualFallback:
    """End the flow in the verdict's state, halt further fills and hand back the manual link."""
    flow.stop(application_id, verdict.state, verdict.reason)
    if monitor is not None:
        monitor.halt(BotWall("unsupported_form", verdict.reason))
    return ManualFallback(verdict.state, verdict.reason, apply_url)
