"""Review pack rendering and edits (FR-20; AC-20; NFR-7).

The pack shows, for every field, the proposed value, its source, the citation excerpts, the
confidence and the status, before anything is typed into a form. Status is always spelled out in
words (never colour alone) and every row says what the user can do next. Edits and rejections
return new plans; the originals are never mutated, and an edit makes the value user-owned.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Final

from atalanta.apply.models import FieldPlan, citation_ref

EXCERPT_CHARS: Final = 160
# Citation id (see `citation_ref`) to the source text it points at; built from the AnswerContext.
Excerpts = Mapping[str, str]
_NEXT_STEP: Final = {
    "ready": "approve, edit or reject",
    "needs_user": "enter a value, or leave it blank",
    "refused": "the tool never fills this; answer it yourself on the form",
    "unmapped": "enter a value, or leave it blank",
}
_STATUS_ORDER: Final = ("ready", "needs_user", "refused", "unmapped")


def source_of(plan: FieldPlan) -> str:
    """`profile:<key>`, `user_fact`, `llm_answer` or `user_input` (FR-20)."""
    if plan.origin == "profile":
        return f"profile:{plan.rule_id}" if plan.rule_id else "profile"
    return plan.origin


def _shown(value: str | list[str] | None) -> str:
    if value is None:
        return ""
    return ", ".join(value) if isinstance(value, list) else value


def _excerpt(text: str | None) -> str:
    flat = " ".join((text or "(source text unavailable)").split())
    return flat if len(flat) <= EXCERPT_CHARS else flat[: EXCERPT_CHARS - 3] + "..."


def row_dict(plan: FieldPlan, label: str, excerpts: Excerpts | None = None) -> dict[str, object]:
    """One machine-readable row; the JSON pack is a list of these."""
    excerpts = excerpts or {}
    return {
        "field_id": plan.field_id,
        "label": label,
        "status": plan.status,
        "value": plan.value,
        "source": source_of(plan),
        "confidence": plan.confidence,
        "citations": [
            {
                "kind": c.kind,
                "ref": citation_ref(c),
                "excerpt": _excerpt(excerpts.get(citation_ref(c))),
            }
            for c in plan.citations
        ],
        "reason": plan.reason,
        "next_step": _NEXT_STEP[plan.status],
    }


def render_json(
    plans: Sequence[FieldPlan],
    labels: Mapping[str, str] | None = None,
    excerpts: Excerpts | None = None,
) -> str:
    labels = labels or {}
    rows = [row_dict(p, labels.get(p.field_id, p.field_id), excerpts) for p in plans]
    return json.dumps({"summary": dict(_counts(plans)), "fields": rows}, indent=2)


def _counts(plans: Sequence[FieldPlan]) -> Counter[str]:
    counts = Counter(p.status for p in plans)
    return Counter({s: counts[s] for s in _STATUS_ORDER})


def _row_lines(plan: FieldPlan, label: str, number: int, excerpts: Excerpts) -> list[str]:
    confidence = "n/a" if plan.confidence is None else f"{plan.confidence:.2f}"
    lines = [
        f"{number}. {label} [{plan.status.upper()}]",
        f"   value: {_shown(plan.value) or '(none)'}",
        f"   source: {source_of(plan)}   confidence: {confidence}",
    ]
    lines.extend(
        f"   cites {citation_ref(c)}: {_excerpt(excerpts.get(citation_ref(c)))}"
        for c in plan.citations
    )
    if plan.reason:
        lines.append(f"   note: {plan.reason}")
    lines.append(f"   next: {_NEXT_STEP[plan.status]}")
    return lines


def render_text(
    plans: Sequence[FieldPlan],
    labels: Mapping[str, str] | None = None,
    excerpts: Excerpts | None = None,
) -> str:
    """Plain-text pack, readable by keyboard and screen reader (NFR-7)."""
    labels = labels or {}
    excerpts = excerpts or {}
    counts = _counts(plans)
    head = "Review pack: " + ", ".join(f"{counts[s]} {s}" for s in _STATUS_ORDER)
    body: list[str] = []
    for number, plan in enumerate(plans, start=1):
        body.extend(_row_lines(plan, labels.get(plan.field_id, plan.field_id), number, excerpts))
    return "\n".join([head, "", *body]) if body else head + "\nNo fields."


def edit_value(
    plans: Sequence[FieldPlan], field_id: str, value: str | list[str]
) -> list[FieldPlan]:
    """The user typed a value: it is ready and user-owned, with no citations or confidence."""
    return _replace(
        plans,
        field_id,
        status="ready",
        value=value,
        origin="user_input",
        rule_id=None,
        confidence=None,
        citations=[],
        reason="edited by user",
    )


def reject_value(plans: Sequence[FieldPlan], field_id: str) -> list[FieldPlan]:
    """The user rejected the proposal: nothing will be typed into this field."""
    return _replace(plans, field_id, status="needs_user", value=None, reason="rejected by user")


def _replace(plans: Sequence[FieldPlan], field_id: str, **changes: object) -> list[FieldPlan]:
    if field_id not in {p.field_id for p in plans}:
        raise KeyError(f"no such field in the review pack: {field_id}")
    return [p.model_copy(update=changes) if p.field_id == field_id else p for p in plans]
