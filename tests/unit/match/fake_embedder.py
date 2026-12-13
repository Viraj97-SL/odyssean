"""A deterministic stand-in embedder for tests: hashed bag of words, no model, no network."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import HttpUrl

from odyssean.domain.job import (
    EmploymentType,
    Job,
    RoleFamily,
    SalarySource,
    Seniority,
    Skill,
    WorkModel,
)
from odyssean.match.text import job_text

DIMENSION = 32
_WORD = re.compile(r"\w+")


def _slot(word: str) -> int:
    return int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % DIMENSION


class FakeEmbedder:
    """Counts words into `DIMENSION` hashed slots; texts that share words are similar."""

    model_id = "fake/hashed-bow"
    revision = "test-1"
    dimension = DIMENSION
    licence = "MIT"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def document_text(self, posting: Job) -> str:
        return job_text(posting).text

    def query_text(self, cv_text: str) -> str:
        return cv_text

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vectors = []
        for text in texts:
            vector = [0.0] * DIMENSION
            for word in _WORD.findall(text.casefold()):
                vector[_slot(word)] += 1.0
            vectors.append(vector)
        return vectors


def make_job(job_id: str, title: str, description: str, skills: Sequence[str] = ()) -> Job:
    """A synthetic posting with only the fields the match stages read."""
    now = datetime(2026, 12, 1, tzinfo=UTC)
    return Job(
        job_id=job_id,
        source="fake",
        source_job_id=job_id,
        source_url=HttpUrl(f"https://example.org/{job_id}"),
        title=title,
        company_name="Acme",
        company_norm="acme",
        location_raw="London",
        work_model=WorkModel.HYBRID,
        employment_type=EmploymentType.FULL_TIME,
        description_text=description,
        truncated=False,
        description_hash="h" + job_id,
        salary_source=SalarySource.NONE,
        first_seen_at=now,
        last_seen_at=now,
        role_family=RoleFamily.ML_ENGINEER,
        seniority=Seniority.MID,
        skills=[Skill(label=s) for s in skills],
        dedup_cluster_id=job_id,
        is_canonical=True,
        enrichment_version="rules-1",
        provenance={},
        pii_stripped=True,
    )
