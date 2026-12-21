"""Posting vectors kept on disk between runs (SPEC-006 FR-13, C48).

`EmbeddingCache` lives for one process, so every new run embedded every posting again: about
fifteen minutes for ten thousand postings on a laptop CPU. This cache adds a small SQLite file
under the data directory, keyed like the in-memory cache by model id, revision and the content
hash of the text. Unchanged postings are then read back instead of embedded.

Only posting text is passed through it (`DenseRetriever` embeds the query separately, in
memory), so the file never holds a vector derived from a CV. A file that cannot be read is
replaced: the cache is an optimisation and must not fail a run.

It lives in `storage`, not `match`: no module in `match` writes a file (SPEC-002 AC-37), and
this one holds public posting text only.
"""

from __future__ import annotations

import logging
import sqlite3
from array import array
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Final

from odyssean.match.embedders import Embedder, EmbeddingCache

_SCHEMA: Final = (
    "create table if not exists embedding ("
    "model_id text not null, revision text not null, content_hash text not null, "
    "vector blob not null, primary key (model_id, revision, content_hash))"
)
_FLOAT64: Final = "d"  # exact round trip: a cached run ranks exactly like the run that embedded

_log = logging.getLogger(__name__)
Key = tuple[str, str, str]


class DiskEmbeddingCache(EmbeddingCache):
    """An `EmbeddingCache` whose vectors are also stored in a SQLite file."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self._path = path
        self._loaded: set[tuple[str, str]] = set()

    def embed(self, embedder: Embedder, texts: Sequence[str]) -> list[list[float]]:
        self._load(embedder.model_id, embedder.revision)
        known = set(self._vectors)
        vectors = super().embed(embedder, texts)
        self._save({key: self._vectors[key] for key in self._vectors.keys() - known})
        return vectors

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self._path)
        try:
            connection.execute(_SCHEMA)
        except sqlite3.DatabaseError:
            connection.close()  # or the damaged file cannot be removed on Windows
            raise
        return connection

    def _load(self, model_id: str, revision: str) -> None:
        if (model_id, revision) in self._loaded:
            return
        self._loaded.add((model_id, revision))
        query = "select content_hash, vector from embedding where model_id = ? and revision = ?"
        try:
            with closing(self._connect()) as connection:
                rows = connection.execute(query, (model_id, revision)).fetchall()
        except sqlite3.DatabaseError:
            _log.warning("embedding_cache_unreadable")
            self._path.unlink(missing_ok=True)
            return
        for content_hash, blob in rows:
            vector = array(_FLOAT64)
            vector.frombytes(blob)
            self._vectors[(model_id, revision, content_hash)] = vector.tolist()

    def _save(self, fresh: dict[Key, list[float]]) -> None:
        if not fresh:
            return
        rows = [(*key, array(_FLOAT64, vector).tobytes()) for key, vector in fresh.items()]
        try:
            with closing(self._connect()) as connection, connection:
                connection.executemany("insert or replace into embedding values (?, ?, ?, ?)", rows)
        except (sqlite3.DatabaseError, OSError):
            _log.warning("embedding_cache_not_saved")
