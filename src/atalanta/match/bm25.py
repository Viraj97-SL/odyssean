"""BM25 retriever over the filtered candidate set (FR-16), on `bm25s` (the `ml` extra).

Ties are broken by `job_id`, and the corpus is sorted by `job_id` before indexing, so the result
does not depend on input order. Scores are rounded before comparing, so float noise cannot
reorder equal documents. Documents that share no term with the query are not returned.
`bm25s` is imported lazily: without the extra, `Bm25Index.build` raises `Bm25MissingError` and
the matching stage reports itself degraded (FR-22).
"""

from __future__ import annotations

import importlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from atalanta.domain.errors import AtalantaError
from atalanta.domain.job import Job
from atalanta.match.text import job_text

WORD_REGEX: Final = r"(?u)\b\w+\b"
STOPWORDS: Final = "en"
SCORE_DECIMALS: Final = 9


class Bm25MissingError(AtalantaError):
    """The `bm25s` package (extra `ml`) is not installed."""


@dataclass(frozen=True)
class RetrievalHit:
    job_id: str
    score: float
    rank: int  # 1-based


def _load_bm25s() -> Any:
    try:
        return importlib.import_module("bm25s")
    except ImportError as exc:
        raise Bm25MissingError("bm25s is not installed (install the `ml` extra)") from exc


def _tokens(module: Any, texts: list[str]) -> list[list[str]]:
    result: list[list[str]] = module.tokenize(
        texts,
        token_pattern=WORD_REGEX,
        stopwords=STOPWORDS,
        return_ids=False,
        show_progress=False,
    )
    return result


class Bm25Index:
    """An in-memory BM25 index; build it once per match run over the candidates."""

    def __init__(self, job_ids: tuple[str, ...], module: Any, retriever: Any) -> None:
        self._job_ids = job_ids
        self._module = module
        self._retriever = retriever

    @property
    def size(self) -> int:
        return len(self._job_ids)

    @classmethod
    def build(cls, documents: Iterable[tuple[str, str]]) -> Bm25Index:
        """Index `(job_id, text)` pairs; ids must be unique."""
        module = _load_bm25s()
        ordered = sorted(documents, key=lambda pair: pair[0])
        ids = tuple(job_id for job_id, _ in ordered)
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate job_id in the BM25 corpus")
        if not ordered:
            return cls(ids, module, None)
        retriever = module.BM25()
        corpus = _tokens(module, [text for _, text in ordered])
        retriever.index(corpus, show_progress=False)
        return cls(ids, module, retriever)

    def search(self, query: str, top_k: int) -> list[RetrievalHit]:
        """The best `top_k` documents by BM25 score, ties by ascending `job_id`."""
        if top_k <= 0 or self._retriever is None:
            return []
        query_tokens = _tokens(self._module, [query])[0]
        if not query_tokens:
            return []
        scores = [float(x) for x in self._retriever.get_scores(query_tokens)]
        ranked = sorted(
            (
                (-round(float(score), SCORE_DECIMALS), job_id, float(score))
                for job_id, score in zip(self._job_ids, scores, strict=True)
                if score > 0
            ),
            key=lambda item: (item[0], item[1]),
        )[:top_k]
        return [RetrievalHit(job_id, raw, rank) for rank, (_, job_id, raw) in enumerate(ranked, 1)]


def build_job_index(postings: Sequence[Job]) -> Bm25Index:
    """Index the filtered candidate jobs by their deterministic text (`match.text.job_text`)."""
    return Bm25Index.build((posting.job_id, job_text(posting).text) for posting in postings)
