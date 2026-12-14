"""Local, git-ignored text cache for the postings a human labels (SPEC-005 FR-3, T-57).

Label files never hold posting text. The labeller still needs to read the posting, so at sampling
time the PII-stripped text is copied into `data_dir/eval/<set>/postings.jsonl`. Each entry keeps
the job's `description_hash` (what the label is bound to) and the SHA-256 of the cached text, so
a changed or hand-edited entry is refused. Text is passed through the PII stripper again at
display time. A job that was purged, or whose posting changed, is `missing` or `drifted`, which
`eval verify` reports as `unavailable`, never as a wrong label.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from odyssean.domain.errors import OdysseanError
from odyssean.pii.strip import strip_pii

CACHE_DIRNAME: Final = "eval"
CACHE_FILENAME: Final = "postings.jsonl"


class TextCacheError(OdysseanError):
    """A posting cannot be cached: its text does not match its description hash."""


class CacheStatus(StrEnum):
    OK = "ok"
    MISSING = "missing"  # never cached, or purged
    DRIFTED = "drifted"  # the job's description_hash is no longer the one cached
    TAMPERED = "tampered"  # the cached text does not match its own hash


@dataclass(frozen=True)
class PostingText:
    """What the sampler copies for one job. `truncated` texts cannot be checked against the hash."""

    job_id: str
    text: str
    description_hash: str
    truncated: bool


@dataclass(frozen=True)
class CacheLookup:
    status: CacheStatus
    text: str | None


class _Entry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str
    description_hash: str
    text_sha256: str
    truncated: bool
    text: str


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TextCache:
    """The cache of one labelling set under `data_dir`."""

    def __init__(self, data_dir: Path, set_name: str) -> None:
        self.path = data_dir / CACHE_DIRNAME / set_name / CACHE_FILENAME

    def _entries(self) -> dict[str, _Entry]:
        if not self.path.is_file():
            return {}
        lines = self.path.read_text(encoding="utf-8").splitlines()
        entries = [_Entry.model_validate_json(line) for line in lines if line.strip()]
        return {entry.job_id: entry for entry in entries}

    def add_all(self, postings: Iterable[PostingText]) -> None:
        """Strip, check and store `postings`, replacing earlier entries of the same job."""
        entries = self._entries()
        for posting in postings:
            if not posting.truncated and _sha256(posting.text) != posting.description_hash:
                raise TextCacheError(f"{posting.job_id}: text does not match its description_hash")
            stripped = strip_pii(posting.text).text
            entries[posting.job_id] = _Entry(
                job_id=posting.job_id,
                description_hash=posting.description_hash,
                text_sha256=_sha256(stripped),
                truncated=posting.truncated,
                text=stripped,
            )
        self._write(entries)

    def _write(self, entries: dict[str, _Entry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = "".join(json.dumps(e.model_dump()) + "\n" for _, e in sorted(entries.items()))
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(body, encoding="utf-8", newline="\n")
        os.replace(temporary, self.path)

    def lookup(self, job_id: str, description_hash: str) -> CacheLookup:
        """The text for `job_id` if it is cached, untampered and still matches its hash."""
        try:
            entry = self._entries().get(job_id)
        except ValueError:  # a line that is not a valid entry: refuse the whole file's content
            return CacheLookup(CacheStatus.TAMPERED, None)
        if entry is None:
            return CacheLookup(CacheStatus.MISSING, None)
        if _sha256(entry.text) != entry.text_sha256:
            return CacheLookup(CacheStatus.TAMPERED, None)
        if entry.description_hash != description_hash:
            return CacheLookup(CacheStatus.DRIFTED, None)
        return CacheLookup(CacheStatus.OK, strip_pii(entry.text).text)
