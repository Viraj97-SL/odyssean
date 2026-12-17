"""The CV-job pair set an EXP-019 run reads (FR-16): queries with graded candidate postings.

One query is one CV text and the postings the maintainer graded against it (0 to 3). The file is
produced locally by joining the committed label ids with the git-ignored text cache; this module
only validates and hashes it. It is never committed (it holds text).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

MAX_GRADE = 3


class PairSetError(Exception):
    """The pair-set file is missing, unreadable or invalid."""


class PairCandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    text: str
    grade: int = Field(ge=0, le=MAX_GRADE)


class PairQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    query_id: str = Field(min_length=1)
    cv_text: str = Field(min_length=1)
    candidates: list[PairCandidate] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_candidates(self) -> PairQuery:
        ids = [c.job_id for c in self.candidates]
        if len(set(ids)) != len(ids):
            raise ValueError(f"query {self.query_id}: duplicate job_id")
        return self


class PairSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    queries: list[PairQuery] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_queries(self) -> PairSet:
        ids = [q.query_id for q in self.queries]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate query_id")
        return self


def load_pair_set(path: Path) -> tuple[PairSet, str]:
    """The validated pair set and the SHA-256 of the file's bytes."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise PairSetError(f"cannot read the pair set {path}") from exc
    try:
        return PairSet.model_validate_json(raw), hashlib.sha256(raw).hexdigest()
    except ValidationError as exc:
        raise PairSetError(f"invalid pair set {path.name}: {exc.error_count()} errors") from exc
