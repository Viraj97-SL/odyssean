"""Active-content screen for CV files (FR-1, T-28, C18).

A CV that carries code is refused before any parser opens it. The screen looks at structure only
and never executes, renders or extracts anything: PDF action keys in the raw bytes and in
inflated flate streams (object streams hide dictionaries), DOCX zip entry names, content types
and relationship files. Findings name a kind and nothing from the document, so they are safe to
log. A file this screen cannot read is not judged here: container checks report it.
"""

from __future__ import annotations

import re
import zipfile
import zlib
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from typing import Final

MAX_INFLATED_BYTES: Final = 32 * 1024 * 1024  # total across all PDF streams
MAX_DOCX_UNCOMPRESSED_BYTES: Final = 100 * 1024 * 1024
MAX_DOCX_ENTRIES: Final = 2000
MAX_SMALL_PART_BYTES: Final = 1024 * 1024  # content types and relationship files


class ActiveContentKind(StrEnum):
    PDF_JAVASCRIPT = "pdf_javascript"
    PDF_LAUNCH = "pdf_launch"
    PDF_EMBEDDED_FILE = "pdf_embedded_file"
    DOCX_MACRO = "docx_macro"
    DOCX_OLE = "docx_ole_object"
    DOCX_ACTIVEX = "docx_activex"
    DOCX_REMOTE_TEMPLATE = "docx_remote_template"
    ARCHIVE_BOMB = "archive_bomb"


_LABEL: Final = {
    ActiveContentKind.PDF_JAVASCRIPT: "the PDF contains JavaScript",
    ActiveContentKind.PDF_LAUNCH: "the PDF contains a launch action",
    ActiveContentKind.PDF_EMBEDDED_FILE: "the PDF contains an embedded file",
    ActiveContentKind.DOCX_MACRO: "the DOCX contains a macro",
    ActiveContentKind.DOCX_OLE: "the DOCX contains an embedded OLE object",
    ActiveContentKind.DOCX_ACTIVEX: "the DOCX contains an ActiveX control",
    ActiveContentKind.DOCX_REMOTE_TEMPLATE: "the DOCX loads a remote template or object",
    ActiveContentKind.ARCHIVE_BOMB: "the DOCX expands to an unreasonable size",
}
_PDF_KEYS: Final = (
    (re.compile(rb"/(?:JavaScript|JS)(?![A-Za-z0-9])"), ActiveContentKind.PDF_JAVASCRIPT),
    (re.compile(rb"/Launch(?![A-Za-z0-9])"), ActiveContentKind.PDF_LAUNCH),
    (re.compile(rb"/EmbeddedFiles?(?![A-Za-z0-9])"), ActiveContentKind.PDF_EMBEDDED_FILE),
)
_PDF_NAME_ESCAPE: Final = re.compile(rb"#([0-9A-Fa-f]{2})")
_PDF_STREAM: Final = re.compile(rb"stream\r?\n(.*?)endstream", re.DOTALL)
_REMOTE_REL: Final = re.compile(
    r'TargetMode="External"[^>]*Type="[^"]*/(?:attachedTemplate|oleObject|frame)"'
    r'|Type="[^"]*/(?:attachedTemplate|oleObject|frame)"[^>]*TargetMode="External"'
)


@dataclass(frozen=True)
class Finding:
    kind: ActiveContentKind

    @property
    def message(self) -> str:
        return _LABEL[self.kind]


def _unescape_names(data: bytes) -> bytes:
    return _PDF_NAME_ESCAPE.sub(lambda m: bytes([int(m.group(1), 16)]), data)


def _inflated_streams(data: bytes) -> list[bytes]:
    """Inflate flate streams within a total budget; other streams (images, fonts) are skipped."""
    out: list[bytes] = []
    budget = MAX_INFLATED_BYTES
    for match in _PDF_STREAM.finditer(data):
        if budget <= 0:
            break
        try:
            inflated = zlib.decompressobj().decompress(match.group(1), budget)
        except zlib.error:
            continue  # not a flate stream: nothing to read
        budget -= len(inflated)
        out.append(inflated)
    return out


def _screen_pdf(data: bytes) -> set[ActiveContentKind]:
    found: set[ActiveContentKind] = set()
    for chunk in (data, *_inflated_streams(data)):
        text = _unescape_names(chunk)
        found |= {kind for pattern, kind in _PDF_KEYS if pattern.search(text)}
    return found


def _read_small(archive: zipfile.ZipFile, name: str) -> str:
    with archive.open(name) as handle:
        return handle.read(MAX_SMALL_PART_BYTES).decode("utf-8", errors="replace")


def _screen_docx_names(names: list[str]) -> set[ActiveContentKind]:
    found: set[ActiveContentKind] = set()
    for name in (n.lower() for n in names):
        if name.endswith(("vbaproject.bin", "vbadata.xml")):
            found.add(ActiveContentKind.DOCX_MACRO)
        if "/embeddings/" in name or "oleobject" in name:
            found.add(ActiveContentKind.DOCX_OLE)
        if "/activex/" in name:
            found.add(ActiveContentKind.DOCX_ACTIVEX)
    return found


def _screen_docx_parts(archive: zipfile.ZipFile) -> set[ActiveContentKind]:
    found: set[ActiveContentKind] = set()
    names = archive.namelist()
    if "[Content_Types].xml" in names and "macroEnabled" in _read_small(
        archive, "[Content_Types].xml"
    ):
        found.add(ActiveContentKind.DOCX_MACRO)
    for name in names:
        if name.endswith(".rels") and _REMOTE_REL.search(_read_small(archive, name)):
            found.add(ActiveContentKind.DOCX_REMOTE_TEMPLATE)
    return found


def _screen_docx(data: bytes) -> set[ActiveContentKind]:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            total = sum(info.file_size for info in infos)
            if len(infos) > MAX_DOCX_ENTRIES or total > MAX_DOCX_UNCOMPRESSED_BYTES:
                return {ActiveContentKind.ARCHIVE_BOMB}  # do not open anything inside
            found = _screen_docx_names([info.filename for info in infos])
            return found | _screen_docx_parts(archive)
    except (zipfile.BadZipFile, OSError):
        return set()  # unreadable container: reported by the container check


def screen_active_content(data: bytes, extension: str) -> tuple[Finding, ...]:
    """Findings for `data` (`.pdf` or `.docx`), in a stable order; empty when clean."""
    kinds = _screen_pdf(data) if extension == ".pdf" else _screen_docx(data)
    return tuple(Finding(kind) for kind in ActiveContentKind if kind in kinds)
