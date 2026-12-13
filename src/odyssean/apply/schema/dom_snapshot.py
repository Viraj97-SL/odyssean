"""DOM snapshot extractor (FR-10, FR-33; A27).

One fixed, reviewed script runs inside the page through `page.evaluate` and returns plain JSON
describing the form controls. Nothing here parses HTML in Python, and nothing from the page is
ever executed or fed to an action chooser: label, help and option text are untrusted data that
the schema merge and the mapping rules read (FR-33). The script is registered with `ActionGuard`
as a read-only script, which refuses it if it ever grows a submit, click, network, navigation or
obfuscation construct. It only reads: no event is dispatched, no value is written, no control is
focused.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from odyssean.apply.guard import Action, ActionGuard

SNAPSHOT_SCRIPT_ID: Final = "dom_snapshot_v1"
MAX_TEXT_CHARS: Final = 300
MAX_ELEMENTS: Final = 400
MAX_OPTIONS: Final = 100

# The script is an arrow function (the guard bans the word "function" and any string concatenation
# trick). It reads attributes and computed styles only.
SNAPSHOT_SCRIPT: Final = r"""() => {
  const MAX_TEXT = 300;
  const MAX_ELEMENTS = 400;
  const MAX_OPTIONS = 100;
  const FIELD_TYPES = new Set(['text', 'email', 'tel', 'url', 'number', 'search', 'date', 'month',
    'week', 'time', 'datetime-local', 'password', 'file', 'checkbox', 'radio', 'hidden', 'range',
    'color']);
  const clip = (s) => String(s === null || s === undefined ? '' : s).replace(/\s+/g, ' ').trim()
    .slice(0, MAX_TEXT);
  const cleanText = (node) => {
    if (!node) return '';
    const copy = node.cloneNode(true);
    copy.querySelectorAll('label, input, select, textarea, button, script, style')
      .forEach((x) => x.remove());
    return clip(copy.textContent);
  };
  const byIds = (ids) => (ids || '').split(/\s+/).filter((i) => i)
    .map((i) => document.getElementById(i)).filter((n) => n);
  const hiddenReasons = (el) => {
    const reasons = new Set();
    if (el.type === 'hidden') reasons.add('type_hidden');
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      if (n.hasAttribute('hidden')) reasons.add('hidden_attribute');
      if (n.getAttribute('aria-hidden') === 'true') {
        reasons.add('aria_hidden');
      }
      const cs = window.getComputedStyle(n);
      if (cs.display === 'none') reasons.add('display_none');
      if (cs.visibility === 'hidden') reasons.add('visibility_hidden');
      if (cs.opacity === '0') reasons.add('opacity_zero');
    }
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) reasons.add('zero_size');
    if (r.right + window.scrollX <= 0 || r.bottom + window.scrollY <= 0) reasons.add('off_screen');
    return Array.from(reasons).sort();
  };
  const ownLabel = (el) => {
    const choice = el.type === 'radio' || el.type === 'checkbox';
    const first = el.labels && el.labels.length ? el.labels[0] : null;
    const own = choice ? (el.closest('label') || first) : first;
    if (own) return cleanText(own);
    const named = byIds(el.getAttribute('aria-labelledby')).map(cleanText).join(' ');
    return clip(named || el.getAttribute('aria-label') || '');
  };
  const GROUPS = 'fieldset, [role=radiogroup], [role=group]';
  const nameGroup = (group) => {
    const legend = group.tagName === 'FIELDSET' ? group.querySelector('legend') : null;
    const named = byIds(group.getAttribute('aria-labelledby')).map(cleanText).join(' ');
    const sel = `label[for="${CSS.escape(group.id)}"]`;
    const pointed = group.id ? document.querySelector(sel) : null;
    return cleanText(legend) || named || clip(group.getAttribute('aria-label'))
      || cleanText(pointed);
  };
  const groupLabel = (el) => {
    let g = el.closest(GROUPS);
    while (g) {
      const found = nameGroup(g);
      if (found) return found;
      g = g.parentElement ? g.parentElement.closest(GROUPS) : null;
    }
    const inner = el.closest('label');
    const outer = inner && inner.parentElement ? inner.parentElement.closest('label') : null;
    return outer ? cleanText(outer) : '';
  };
  const isChoice = (el) => el.type === 'radio' || el.type === 'checkbox';
  const describe = (el, index) => {
    const tag = el.tagName.toLowerCase();
    const form = el.form;
    const options = tag === 'select'
      ? Array.from(el.options).slice(0, MAX_OPTIONS)
        .map((o) => ({ label: clip(o.textContent), value: clip(o.value) }))
      : [];
    return {
      index,
      tag,
      type: tag === 'select' ? (el.multiple ? 'select-multiple' : 'select-one') : el.type || tag,
      name: clip(el.getAttribute('name')),
      id: clip(el.id),
      label: ownLabel(el),
      group_label: isChoice(el) ? groupLabel(el) : '',
      section: clip((el.closest('fieldset') && el.closest('fieldset').querySelector('legend')
        ? el.closest('fieldset').querySelector('legend').textContent : '')),
      aria_label: clip(el.getAttribute('aria-label')),
      help: byIds(el.getAttribute('aria-describedby')).map(cleanText).join(' ').slice(0, MAX_TEXT),
      placeholder: clip(el.getAttribute('placeholder')),
      value: isChoice(el) ? clip(el.value) : '',
      required: el.required === true || el.getAttribute('aria-required') === 'true'
        || el.getAttribute('data-required') === 'true',
      disabled: el.disabled === true,
      read_only: el.readOnly === true,
      multiple: el.multiple === true,
      autocomplete: clip(el.getAttribute('autocomplete')),
      accept: clip(el.getAttribute('accept')),
      max_length: el.maxLength > 0 ? el.maxLength : null,
      form_action: form ? clip(form.getAttribute('action')) : null,
      tab_index: el.hasAttribute('tabindex') ? el.tabIndex : null,
      reasons: hiddenReasons(el),
      options,
    };
  };
  const fields = [];
  const controls = [];
  let truncated = false;
  document.querySelectorAll('input, select, textarea, button').forEach((el) => {
    if (fields.length + controls.length >= MAX_ELEMENTS) { truncated = true; return; }
    const tag = el.tagName.toLowerCase();
    const isField = tag === 'select' || tag === 'textarea' || (tag === 'input'
      && FIELD_TYPES.has(el.type));
    if (isField) {
      fields.push(describe(el, fields.length));
    } else {
      controls.push({
        tag,
        type: clip(el.getAttribute('type')),
        text: clip(el.textContent || el.getAttribute('value') || el.getAttribute('aria-label')),
        id: clip(el.id),
        reasons: hiddenReasons(el),
      });
    }
  });
  return { fields, controls, truncated };
}"""

Kind = Literal[
    "text",
    "email",
    "tel",
    "url",
    "textarea",
    "select",
    "multiselect",
    "checkbox",
    "checkbox_group",
    "radio",
    "file",
    "date",
    "number",
    "password",
    "hidden",
    "other",
]
_KIND_BY_TYPE: Final[dict[str, Kind]] = {
    "text": "text",
    "search": "text",
    "email": "email",
    "tel": "tel",
    "url": "url",
    "textarea": "textarea",
    "select-one": "select",
    "select-multiple": "multiselect",
    "file": "file",
    "date": "date",
    "month": "date",
    "week": "date",
    "time": "date",
    "datetime-local": "date",
    "number": "number",
    "password": "password",
    "hidden": "hidden",
}
_ASTERISK: Final = re.compile(r"\s*\*+\s*$")


class SnapshotError(ValueError):
    """The page returned something the fixed script cannot have produced."""


class _Data(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SnapshotOption(_Data):
    label: str = Field(max_length=MAX_TEXT_CHARS)
    value: str = Field(max_length=MAX_TEXT_CHARS)


class SnapshotField(_Data):
    """One control as the page presents it. All text is untrusted page data (FR-33)."""

    index: int = Field(ge=0)
    tag: str
    type: str
    name: str = Field(max_length=MAX_TEXT_CHARS)
    id: str = Field(max_length=MAX_TEXT_CHARS)
    label: str = Field(max_length=MAX_TEXT_CHARS)
    group_label: str = Field(max_length=MAX_TEXT_CHARS)
    section: str = Field(max_length=MAX_TEXT_CHARS)
    aria_label: str = Field(max_length=MAX_TEXT_CHARS)
    help: str = Field(max_length=MAX_TEXT_CHARS)
    placeholder: str = Field(max_length=MAX_TEXT_CHARS)
    value: str = Field(max_length=MAX_TEXT_CHARS)
    required: bool
    disabled: bool
    read_only: bool
    multiple: bool
    autocomplete: str = Field(max_length=MAX_TEXT_CHARS)
    accept: str = Field(max_length=MAX_TEXT_CHARS)
    max_length: int | None = Field(ge=1)
    tab_index: int | None = None  # set only when the element has a tabindex attribute
    form_action: str | None = Field(max_length=MAX_TEXT_CHARS)
    reasons: tuple[str, ...]
    options: tuple[SnapshotOption, ...] = Field(max_length=MAX_OPTIONS)

    @property
    def visible(self) -> bool:
        return not self.reasons


class SnapshotControl(_Data):
    """A button-like element; recorded so the ActionGuard can see every submit candidate."""

    tag: str
    type: str = Field(max_length=MAX_TEXT_CHARS)
    text: str = Field(max_length=MAX_TEXT_CHARS)
    id: str = Field(max_length=MAX_TEXT_CHARS)
    reasons: tuple[str, ...]


class LogicalField(_Data):
    """A fillable question: one or more elements that share a name (radio and checkbox groups)."""

    name: str
    label: str
    kind: Kind
    required: bool
    options: tuple[str, ...]
    visible: bool
    reasons: tuple[str, ...]
    element_indexes: tuple[int, ...]


class DomSnapshot(_Data):
    fields: tuple[SnapshotField, ...]
    controls: tuple[SnapshotControl, ...]
    truncated: bool

    def logical_fields(self) -> list[LogicalField]:
        """Group elements by name into questions; order follows the page."""
        groups: dict[str, list[SnapshotField]] = defaultdict(list)
        order: list[str] = []
        for field in self.fields:
            key = field.name or f"#{field.index}"
            if key not in groups:
                order.append(key)
            groups[key].append(field)
        return [_logical(key, groups[key]) for key in order]


def clean_label(label: str) -> str:
    """Strip the trailing required marker some forms put in the label text."""
    return _ASTERISK.sub("", label).strip()


def _has_marker(label: str) -> bool:
    return bool(_ASTERISK.search(label))


def _logical(key: str, members: Sequence[SnapshotField]) -> LogicalField:
    first = members[0]
    kind: Kind = _KIND_BY_TYPE.get(first.type, "other")
    options: tuple[str, ...] = tuple(o.label for o in first.options if o.value)  # skip placeholder
    label = first.label or first.aria_label or first.placeholder
    if first.type in {"radio", "checkbox"}:
        kind = "radio" if first.type == "radio" else "checkbox"
        if len(members) > 1 or key.endswith("[]"):
            kind = "checkbox_group" if first.type == "checkbox" else "radio"
            options = tuple(m.label or m.value for m in members)
            label = first.group_label or label
        elif first.group_label and not first.label:
            label = first.group_label
    reasons = tuple(sorted({r for m in members for r in m.reasons}))
    marked = _has_marker(first.group_label) or _has_marker(first.label)
    return LogicalField(
        name=first.name,
        label=clean_label(label),
        kind=kind,
        required=marked or any(m.required for m in members),
        options=options,
        visible=all(m.visible for m in members),
        reasons=reasons,
        element_indexes=tuple(m.index for m in members),
    )


def parse_snapshot(raw: object) -> DomSnapshot:
    """Validate the script's JSON; anything unexpected is an error, never a guess."""
    try:
        snapshot = DomSnapshot.model_validate(raw)
    except ValidationError as exc:
        raise SnapshotError(f"unexpected DOM snapshot shape: {exc.error_count()} errors") from exc
    if len(snapshot.fields) + len(snapshot.controls) > MAX_ELEMENTS:
        raise SnapshotError("DOM snapshot exceeds the element cap")
    return snapshot


class _Evaluator(Protocol):
    def evaluate(self, expression: str) -> Any: ...


def register_snapshot_script(guard: ActionGuard) -> str:
    """Register the fixed script with the guard (refuses submit-capable code); returns its hash."""
    return guard.register_script(SNAPSHOT_SCRIPT_ID, SNAPSHOT_SCRIPT)


def take_snapshot(page: _Evaluator, guard: ActionGuard) -> DomSnapshot:
    """Run the registered script as a guard-approved `read` and validate what comes back."""
    guard.authorize(Action("read", script_id=SNAPSHOT_SCRIPT_ID))
    return parse_snapshot(page.evaluate(SNAPSHOT_SCRIPT))
