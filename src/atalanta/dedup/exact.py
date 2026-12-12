"""Exact de-duplication (FR-17).

Two keys. Across runs a posting is identified by `(source, source_job_id)`: a repeat sighting
updates `last_seen_at` and creates nothing. Across sources the stable key is a hash of the
normalised company, title and location; postings sharing it are one job, and the earliest seen
is canonical.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from typing import Final

from sqlalchemy import Connection, select, update

from atalanta.dedup.models import Candidate, Merge, MergeRule
from atalanta.storage.tables import job as job_table

_NON_WORD: Final = re.compile(r"[^\w\s]|_")
_EXACT_SIMILARITY: Final = 1.0


def fold_text(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(_NON_WORD.sub(" ", folded).split())


def stable_key(company_norm: str, title: str, location_raw: str) -> str:
    """Hash of the folded company, title and location (case, spacing and punctuation ignored)."""
    parts = (fold_text(company_norm), fold_text(title), fold_text(location_raw))
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def exact_merges(candidates: Iterable[Candidate]) -> list[Merge]:
    """Merge later postings with an equal stable key into the earliest one."""
    roots: dict[str, str] = {}
    merges: list[Merge] = []
    for cand in sorted(candidates, key=lambda c: c.order):
        key = stable_key(cand.company_norm, cand.title, cand.location_raw)
        root = roots.setdefault(key, cand.job_id)
        if root != cand.job_id:
            merges.append(Merge(cand.job_id, root, MergeRule.EXACT_KEY, _EXACT_SIMILARITY))
    return merges


def record_sighting(conn: Connection, source: str, source_job_id: str, seen_at: datetime) -> None:
    """Move `last_seen_at` forward for a known posting; never backwards, never `first_seen_at`."""
    where = (job_table.c.source == source, job_table.c.source_job_id == source_job_id)
    current = conn.execute(select(job_table.c.last_seen_at).where(*where)).scalar_one_or_none()
    if current is not None and seen_at > current:
        conn.execute(update(job_table).where(*where).values(last_seen_at=seen_at))
