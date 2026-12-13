"""ActionGuard (FR-4, FR-33; AC-4; T-41, T-27): submission is not an action the automation has.

Every page action is described as an `Action` and must pass `ActionGuard.check` before the browser
layer performs it. The verbs are exactly: navigate (allowlisted), read, fill text, select option,
check, uncheck, upload file and scroll. There is no click, key press, script evaluation, or form
submission verb, so nothing here can express "submit". Clicks and Enter presses that are attempted
anyway are denied with a precise reason for the audit log. Custom widgets (a combobox that must be
clicked open) are handled by the browser layer inside the `select_option` verb, on an element the
guard has already approved.

Decisions are made from element facts reported by the browser layer (`ElementInfo`). Anything
missing or unrecognised is denied (fail closed). Page text never influences a decision except as
an additional reason to deny (FR-33).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from odyssean.apply.allowlist import Allowlist

ALLOWED_VERBS: Final = frozenset(
    {"navigate", "read", "fill_text", "select_option", "check", "uncheck", "upload_file", "scroll"}
)
DEFAULT_SUBMIT_LABELS: Final = (
    "submit",
    "submit application",
    "review and submit",
    "apply",
    "apply now",
    "apply for this job",
    "send application",
    "finish",
    "finish application",
    "complete application",
)
_CLICK_VERBS: Final = frozenset({"click", "dblclick", "tap"})
_KEY_VERBS: Final = frozenset({"press", "press_key", "type", "keyboard.press", "key"})
_SUBMIT_VERBS: Final = frozenset({"submit", "form_submit", "requestsubmit", "request_submit"})
_ENTER_KEYS: Final = frozenset({"enter", "return", "numpadenter"})
_TEXT_INPUT_TYPES: Final = frozenset(
    {None, "", "text", "email", "tel", "url", "number", "search", "date", "month", "week"}
)
_CHOICE_ROLES: Final = frozenset({"combobox", "listbox", "option", "menuitemradio", "radio"})
_CHECK_ROLES: Final = frozenset({"checkbox", "radio", "switch", "menuitemcheckbox"})
_SUBMIT_INPUT_TYPES: Final = frozenset({"submit", "image", "button", "reset"})
_BANNED_SCRIPT: Final = re.compile(
    r"submit|\.click\b|\bclick\s*\(|dispatchEvent|fetch\s*\(|XMLHttpRequest|sendBeacon"
    r"|window\s*\.\s*open|\blocation\b|\beval\b|\bFunction\b|\bimport\s*\(|atob|fromCharCode"
    r"|constructor|Reflect|\bProxy\b|setTimeout|setInterval|\bwith\s*\("
    r"|\]\s*\(|['\"]\s*\+\s*['\"]",
    re.IGNORECASE,
)


class ScriptRejected(ValueError):  # noqa: N818 - a refusal, not an error condition
    """A script contains a submit, network, navigation or obfuscation construct."""


@dataclass(frozen=True)
class ElementInfo:
    """Facts about a DOM element, as reported by the browser layer."""

    tag: str
    type: str | None = None
    role: str | None = None
    name: str = ""  # accessible name (page text: untrusted, only ever used to deny)
    in_form: bool = False
    has_form_action: bool = False
    ancestors: tuple[ElementInfo, ...] = ()
    label_for: ElementInfo | None = None


@dataclass(frozen=True)
class Action:
    verb: str
    element: ElementInfo | None = None
    value: str | None = None
    url: str | None = None
    key: str | None = None
    script_id: str | None = None


@dataclass(frozen=True)
class Decision:
    allowed: bool
    verb: str
    reason: str


class ActionDenied(Exception):  # noqa: N818 - a refusal, not an error condition
    def __init__(self, decision: Decision) -> None:
        super().__init__(f"{decision.verb!r} denied: {decision.reason}")
        self.decision = decision


def _normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text)
    folded = "".join(c for c in folded if unicodedata.category(c) not in {"Cf", "Cc"})
    return " ".join(re.sub(r"[^\w\s]", " ", folded.casefold()).split())


def _is_enter(key: str | None) -> bool:
    if not key:
        return False
    if "\n" in key or "\r" in key:
        return True
    return any(part.strip().casefold() in _ENTER_KEYS for part in key.split("+"))


def _structurally_submit_like(el: ElementInfo) -> bool:
    tag, kind = el.tag.casefold(), (el.type or "").casefold()
    if el.has_form_action:
        return True
    if tag == "button":
        return kind in {"", "submit"}  # a button without a type attribute submits its form
    return tag == "input" and kind in {"submit", "image"}


class ActionGuard:
    def __init__(self, allowlist: Allowlist, extra_submit_labels: Iterable[str] = ()) -> None:
        self._allowlist = allowlist
        labels = (*DEFAULT_SUBMIT_LABELS, *extra_submit_labels)
        self._labels = tuple(dict.fromkeys(n for n in map(_normalise, labels) if n))
        self._scripts: dict[str, str] = {}
        self._denials: list[Decision] = []

    @property
    def denials(self) -> tuple[Decision, ...]:
        return tuple(self._denials)

    def register_script(self, script_id: str, source: str) -> str:
        """Register a fixed read-only script; returns its SHA-256. Refuses submit-capable code."""
        if _BANNED_SCRIPT.search(source):
            raise ScriptRejected(f"script {script_id!r} contains a forbidden construct")
        self._scripts[script_id] = hashlib.sha256(source.encode("utf-8")).hexdigest()
        return self._scripts[script_id]

    def authorize(self, action: Action) -> Decision:
        decision = self.check(action)
        if not decision.allowed:
            raise ActionDenied(decision)
        return decision

    def check(self, action: Action) -> Decision:
        reason = self._deny_reason(action)
        decision = Decision(reason is None, action.verb, reason or "allowed")
        if reason is not None:
            self._denials.append(decision)
        return decision

    # ---- decision logic (returns a denial reason, or None to allow) ----

    def _deny_reason(self, action: Action) -> str | None:
        if action.verb not in ALLOWED_VERBS:
            return self._unknown_verb_reason(action)
        if action.key is not None:  # no allowed verb takes a key press
            return "submit_key" if _is_enter(action.key) else "not_a_verb"
        if action.verb == "navigate":
            return None if action.url and self._allowlist.permits(action.url) else "off_allowlist"
        if action.verb == "scroll":
            return None
        if action.verb == "read":
            return self._read_reason(action)
        return self._element_reason(action)

    def _unknown_verb_reason(self, action: Action) -> str:
        verb = action.verb.strip().casefold()
        if verb in _SUBMIT_VERBS:
            return "form_submit"
        if verb in _KEY_VERBS or _is_enter(action.key):
            return (
                "submit_key" if _is_enter(action.key) or _is_enter(action.value) else "not_a_verb"
            )
        if verb in _CLICK_VERBS and action.element is not None:
            return self._submit_reason(action.element) or "not_a_verb"
        return "not_a_verb"

    def _read_reason(self, action: Action) -> str | None:
        if action.script_id is not None and action.script_id not in self._scripts:
            return "unregistered_script"
        return None

    def _element_reason(self, action: Action) -> str | None:
        element = action.element
        if element is None:
            return "no_element_info"
        return (
            self._submit_reason(element, check_names=self._may_click(action.verb, element))
            or self._type_reason(action.verb, element, action.value)
            or None
        )

    @staticmethod
    def _may_click(verb: str, element: ElementInfo) -> bool:
        """True when carrying out the verb could involve clicking the element."""
        if verb in {"fill_text", "upload_file"}:
            return False
        return not (verb == "select_option" and element.tag.casefold() == "select")

    def _submit_reason(self, element: ElementInfo, *, check_names: bool = True) -> str | None:
        chain = (element, *element.ancestors, *((element.label_for,) if element.label_for else ()))
        if any(_structurally_submit_like(e) for e in chain):
            return "submit_element"
        if check_names and any(self._label_matches(e.name) for e in chain):
            return "submit_label"
        return None

    def _label_matches(self, name: str) -> bool:
        words = f" {_normalise(name)} "
        return any(f" {label} " in words for label in self._labels)

    @staticmethod
    def _type_reason(verb: str, el: ElementInfo, value: str | None) -> str | None:
        tag, kind, role = el.tag.casefold(), (el.type or "").casefold() or None, el.role
        if verb == "fill_text":
            ok = tag == "textarea" or (tag == "input" and kind in _TEXT_INPUT_TYPES)
            ok = ok or (role == "textbox" and tag != "input")
            if not ok:
                return "wrong_element"
            single_line = tag != "textarea" and role != "textbox"
            if single_line and value and ("\n" in value or "\r" in value):
                return "submit_key"
            return None
        if verb == "select_option":
            ok = tag == "select" or role in _CHOICE_ROLES
            return None if ok else "wrong_element"
        if verb in {"check", "uncheck"}:
            ok = (tag == "input" and kind in {"checkbox", "radio"}) or role in _CHECK_ROLES
            return None if ok and kind not in _SUBMIT_INPUT_TYPES else "wrong_element"
        if verb == "upload_file":
            return None if tag == "input" and kind == "file" else "wrong_element"
        return "not_a_verb"  # unreachable for ALLOWED_VERBS; fail closed


__all__ = [
    "ALLOWED_VERBS",
    "DEFAULT_SUBMIT_LABELS",
    "Action",
    "ActionDenied",
    "ActionGuard",
    "Decision",
    "ElementInfo",
    "ScriptRejected",
]
