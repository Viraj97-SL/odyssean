"""Plain data shared by the dedup rules (immutable)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class MergeRule(StrEnum):
    EXACT_KEY = "exact_key"
    MINHASH_LSH = "minhash_lsh"


@dataclass(frozen=True)
class Candidate:
    """The fields of a clean-layer job that dedup reads."""

    job_id: str
    company_norm: str
    title: str
    location_raw: str
    description_text: str
    first_seen_at: datetime

    @property
    def order(self) -> tuple[datetime, str]:
        """Canonical choice order: earliest first seen, then job id (deterministic)."""
        return (self.first_seen_at, self.job_id)


@dataclass(frozen=True)
class Merge:
    """One posting merged into another by one rule, with the similarity that justified it."""

    job_id: str
    merged_into: str
    rule: MergeRule
    similarity: float
