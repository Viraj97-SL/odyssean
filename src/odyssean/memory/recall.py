"""Long-term recall: find stored postings similar to a text (SPEC-006 FR-13).

The long-term memory of scraped data is the jobs database itself, with the embeddings the
matching stage already caches (assumption A2): nothing is copied into a second store. Recall
embeds the query and searches the postings by cosine similarity. When no embedder is available
(the `ml` extra or the model is missing, or dense retrieval is switched off) or the embedder
fails, it falls back to BM25 keyword search and says so in the result.

Retrieved posting text is untrusted. A caller that passes it to a model must fence it as data.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import select

from odyssean.config.settings import Settings
from odyssean.domain.job import Job
from odyssean.match.bm25 import RetrievalHit
from odyssean.match.candidates import load_jobs
from odyssean.match.stages import Bm25Retriever, Retriever
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table

_LOG: Final = logging.getLogger(__name__)
DEFAULT_TOP_K: Final = 10
MAX_TOP_K: Final = 100
Method = Literal["dense", "keyword"]


@dataclass(frozen=True)
class Recalled:
    job_id: str
    title: str
    company_name: str
    score: float
    rank: int


@dataclass(frozen=True)
class RecallResult:
    method: Method  # which search produced the hits
    model_id: str
    searched: int  # how many stored postings were searched
    hits: tuple[Recalled, ...]


def recall_similar(
    query: str,
    jobs: Sequence[Job],
    *,
    dense: Retriever | None,
    keyword: Retriever | None = None,
    top_k: int = DEFAULT_TOP_K,
) -> RecallResult:
    """The `top_k` postings most similar to `query`: dense if it works, else keyword search."""
    top_k = max(1, min(top_k, MAX_TOP_K))
    lexical = keyword or Bm25Retriever()
    method: Method = "keyword"
    used: Retriever = lexical
    hits: list[RetrievalHit] | None = None
    if dense is not None and query.strip() and jobs:
        try:
            hits = dense.retrieve(query, jobs, top_k)
            method, used = "dense", dense
        except Exception as error:  # noqa: BLE001 - any embedder fault means keyword search
            _LOG.warning("recall_dense_failed", extra={"error": type(error).__name__})
    if hits is None:
        hits = lexical.retrieve(query, jobs, top_k) if query.strip() and jobs else []
    by_id = {posting.job_id: posting for posting in jobs}
    recalled = tuple(
        Recalled(h.job_id, by_id[h.job_id].title, by_id[h.job_id].company_name, h.score, h.rank)
        for h in hits
    )
    return RecallResult(method, used.model_id, len(jobs), recalled)


def stored_jobs(settings: Settings) -> list[Job]:
    """Every stored posting that has an enrichment row."""
    engine = create_db_engine(settings)
    try:
        with engine.connect() as conn:
            ids = list(conn.execute(select(job_table.c.job_id)).scalars())
            return load_jobs(conn, ids)
    finally:
        engine.dispose()


def recall_from_store(
    settings: Settings, query: str, *, top_k: int = DEFAULT_TOP_K
) -> RecallResult:
    """Recall over the whole jobs database with the embedder the settings select, if any."""
    from odyssean.match.services import build_match_services

    dense = build_match_services(settings).dense
    return recall_similar(query, stored_jobs(settings), dense=dense, top_k=top_k)
