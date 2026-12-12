"""Response cache for conditional requests (FR-14).

Stores the validators (`ETag`, `Last-Modified`) and body of successful responses so the next fetch
can send `If-None-Match` / `If-Modified-Since` and reuse the body on `304 Not Modified`.

Entries are held in memory and, when a directory is given, also on disk so a later run can
revalidate. Files are named by the SHA-256 of the full URL, so the URL (which may carry an API
key in its query string) never appears in a file name. A damaged file is ignored, not trusted.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("atalanta.http")


@dataclass(frozen=True)
class CacheEntry:
    etag: str | None
    last_modified: str | None
    content_type: str | None
    body: bytes

    @property
    def has_validator(self) -> bool:
        return self.etag is not None or self.last_modified is not None


def cache_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


class ResponseCache:
    """In-memory cache, optionally persisted under `directory`."""

    def __init__(self, directory: Path | None = None) -> None:
        self._directory = directory
        self._memory: dict[str, CacheEntry] = {}
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)

    def get(self, url: str) -> CacheEntry | None:
        key = cache_key(url)
        if key in self._memory:
            return self._memory[key]
        entry = self._read_disk(key)
        if entry is not None:
            self._memory[key] = entry
        return entry

    def put(self, url: str, entry: CacheEntry) -> None:
        key = cache_key(url)
        self._memory[key] = entry
        self._write_disk(key, entry)

    def _path(self, key: str) -> Path | None:
        return None if self._directory is None else self._directory / f"{key}.json"

    def _read_disk(self, key: str) -> CacheEntry | None:
        path = self._path(key)
        if path is None or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return CacheEntry(
                etag=data["etag"],
                last_modified=data["last_modified"],
                content_type=data["content_type"],
                body=base64.b64decode(data["body"], validate=True),
            )
        except (OSError, ValueError, KeyError, TypeError, binascii.Error):
            logger.warning("ignoring unreadable cache entry", extra={"cache_key": key[:12]})
            return None

    def _write_disk(self, key: str, entry: CacheEntry) -> None:
        path = self._path(key)
        if path is None:
            return
        payload = {
            "etag": entry.etag,
            "last_modified": entry.last_modified,
            "content_type": entry.content_type,
            "body": base64.b64encode(entry.body).decode("ascii"),
        }
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temp, path)
