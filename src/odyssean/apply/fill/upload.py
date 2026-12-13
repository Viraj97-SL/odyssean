"""CV and cover-letter upload (A41; FR-13; AC-13).

The CV is the user's original file from the CV store (unmodified, SPEC-002 FR-37). It is copied
byte for byte into a staging directory under a neutral name (`CV.<ext>`, the store keeps no
original filename) and handed to the file input through the `upload_file` verb. The store file's
SHA-256 is checked against the recorded hash first, the file type and size are checked against
the input's `accept` and a size cap before anything is attached, and afterwards the page's own
`files` list is read back (a fixed, guard-registered read-only script) to prove the filename the
form holds. A cover-letter field is filled only from a file the user supplied: with none it stays
blank, and nothing is ever generated.

The staged copy must outlive the call (the browser reads the file at submit time), so give a
staging directory that lives as long as the browser, such as the throwaway profile directory.
"""

from __future__ import annotations

import hashlib
import mimetypes
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from odyssean.apply.fill.base import FillContext, FillOutcome, group_by_name, selector_for
from odyssean.apply.fill.blocks import recognise_blocks
from odyssean.apply.fill.engine import FillEngine
from odyssean.apply.fill.facts import facts_from_snapshot
from odyssean.apply.guard import Action, ActionDenied, ActionGuard, ElementInfo
from odyssean.apply.schema.dom_snapshot import DomSnapshot, SnapshotField
from odyssean.apply.schema.refusal import classify_field

FILE_NAMES_SCRIPT_ID: Final = "file_names_v1"
# A fixed arrow function: for the elements with this name, the file names each one holds.
FILE_NAMES_SCRIPT: Final = (
    "(name) => Array.from(document.getElementsByName(name)).filter((e) => e.type === 'file')"
    ".map((e) => Array.from(e.files).map((f) => f.name))"
)
DEFAULT_MAX_BYTES: Final = 5 * 1024 * 1024
NEUTRAL_STEM: Final = "CV"
_CHUNK: Final = 1024 * 1024

UploadRole = Literal["cv", "cover_letter"]


@dataclass(frozen=True)
class UploadItem:
    """`path` is the CV store file (role `cv`, with its recorded `expected_sha256`) or the file
    the user supplied (role `cover_letter`); `None` leaves a cover-letter field blank."""

    field_id: str
    dom_name: str
    role: UploadRole
    path: Path | None
    expected_sha256: str | None = None


def register_file_names_script(guard: ActionGuard) -> str:
    return guard.register_script(FILE_NAMES_SCRIPT_ID, FILE_NAMES_SCRIPT)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def accepts(accept: str, path: Path) -> bool:
    """True if an `accept` attribute (extensions, MIME types, `type/*`) permits this file."""
    tokens = [t.strip().casefold() for t in accept.split(",") if t.strip()]
    if not tokens:
        return True
    mime = (mimetypes.guess_type(path.name)[0] or "").casefold()
    suffix = path.suffix.casefold()
    return any(
        t in (suffix, mime) or (t.endswith("/*") and mime.startswith(t[:-1])) for t in tokens
    )


def _staged_name(item: UploadItem, source: Path) -> str:
    return f"{NEUTRAL_STEM}{source.suffix}" if item.role == "cv" else source.name


class UploadFiller:
    def __init__(
        self,
        engine: FillEngine,
        staging_dir: Path,
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        self._ctx: FillContext = engine.context
        self._staging = staging_dir
        self._max_bytes = max_bytes

    def fill_files(self, items: Sequence[UploadItem], snapshot: DomSnapshot) -> list[FillOutcome]:
        by_name = group_by_name(snapshot)
        blocks = recognise_blocks(snapshot)
        outcomes = []
        for item in items:
            self._ctx.monitor.require_clear()
            members = by_name.get(item.dom_name, [])
            if not blocks.allows(item.dom_name):
                outcome = FillOutcome(item.field_id, "skipped", "unrecognised_block")
            else:
                outcome = self._upload_one(item, members)
            outcomes.append(outcome)
            self._ctx.record(outcome)
        return outcomes

    def _upload_one(self, item: UploadItem, members: list[SnapshotField]) -> FillOutcome:
        if len(members) != 1:
            return FillOutcome(
                item.field_id, "skipped", "not_found" if not members else "ambiguous"
            )
        field = members[0]
        refusal = classify_field(facts_from_snapshot(field))
        if refusal is not None:
            return FillOutcome(item.field_id, "refused", refusal.reason)
        if field.type != "file" or field.disabled:
            return FillOutcome(item.field_id, "skipped", "unsupported_kind")
        problem = self._precheck(item, field)
        if problem is not None or item.path is None:
            return FillOutcome(item.field_id, "skipped", problem or "no_file")
        return self._attach(item, field, item.path)

    def _precheck(self, item: UploadItem, field: SnapshotField) -> str | None:
        path = item.path
        if path is None:
            return "no_user_file" if item.role == "cover_letter" else "no_cv_file"
        if not path.is_file():
            return "file_missing"
        if path.stat().st_size > self._max_bytes:
            return "file_too_large"
        if not accepts(field.accept, path):
            return "type_not_accepted"
        if item.role == "cv" and item.expected_sha256 and sha256_of(path) != item.expected_sha256:
            return "cv_store_file_changed"
        return None

    def _attach(self, item: UploadItem, field: SnapshotField, source: Path) -> FillOutcome:
        page: Any = self._ctx.page
        guard = self._ctx.guard
        guard.authorize(Action("read", script_id=FILE_NAMES_SCRIPT_ID))
        if any(page.evaluate(FILE_NAMES_SCRIPT, item.dom_name)):
            return FillOutcome(item.field_id, "kept_user_value", "file_already_chosen")
        element = ElementInfo(tag="input", type="file", name=field.label, in_form=True)
        try:
            guard.authorize(Action("upload_file", element, value=source.name))
        except ActionDenied as denied:
            return FillOutcome(item.field_id, "denied", denied.decision.reason)
        staged = self._stage(item, source)
        self._ctx.pace()
        page.locator(selector_for(item.dom_name)).set_input_files(str(staged))
        guard.authorize(Action("read", script_id=FILE_NAMES_SCRIPT_ID))
        shown = page.evaluate(FILE_NAMES_SCRIPT, item.dom_name)
        ok = shown == [[staged.name]]
        return FillOutcome(item.field_id, "filled" if ok else "fill_mismatch")

    def _stage(self, item: UploadItem, source: Path) -> Path:
        self._staging.mkdir(parents=True, exist_ok=True)
        target = self._staging / item.field_id.replace("/", "_") / _staged_name(item, source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        return target
