"""Sentence-transformers adapters for the embedder protocol (FR-17, C48, C49).

Both models come from a pinned local directory (see `embedder_registry`), loaded with no network
and no `trust_remote_code`. `sentence_transformers` is imported only when a model is loaded, so
the base install and the default tests never need it; a missing package is reported as
`StageUnavailableError` and the run records the dense stage as unavailable (FR-22).
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from odyssean.domain.job import Job
from odyssean.match.embedders import QUERY_TITLE_CHARS
from odyssean.match.stages import StageUnavailableError
from odyssean.match.text import job_text, truncate_words

ENCODE_BATCH: Final = 32
Loader = Callable[[str], Any]


@dataclass(frozen=True)
class EmbedderIdentity:
    """What the pinned manifest and the registry say about a model."""

    model_id: str
    revision: str
    dimension: int
    licence: str


def default_loader(path: str) -> Any:
    """Load a SentenceTransformer from `path` only; refuses remote code."""
    try:
        module = importlib.import_module("sentence_transformers")
    except ImportError as exc:
        raise StageUnavailableError(
            "sentence-transformers is not installed (install the `ml` extra)"
        ) from exc
    return module.SentenceTransformer(
        path, device="cpu", local_files_only=True, trust_remote_code=False
    )


class SentenceTransformerEmbedder:
    """Shared encode and identity logic; subclasses set the text recipe."""

    def __init__(self, identity: EmbedderIdentity, path: str, loader: Loader | None = None) -> None:
        self.model_id = identity.model_id
        self.revision = identity.revision
        self.dimension = identity.dimension
        self.licence = identity.licence
        self._model = (loader or default_loader)(path)
        actual = int(self._model.get_sentence_embedding_dimension())
        if actual != self.dimension:
            raise StageUnavailableError(
                f"{self.model_id}: model dimension {actual} differs from the registry"
                f" ({self.dimension})"
            )

    def document_text(self, posting: Job) -> str:
        return job_text(posting).text

    def query_text(self, cv_text: str) -> str:
        return cv_text

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        encoded = self._model.encode(
            list(texts),
            batch_size=ENCODE_BATCH,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return [[float(x) for x in row] for row in encoded]


class SbertEmbedder(SentenceTransformerEmbedder):
    """all-MiniLM-L6-v2, the v0.x model: title, skills and an excerpt of each posting."""


class JobBertEmbedder(SentenceTransformerEmbedder):
    """JobBERT-v2: trained on job titles, so a posting is embedded by its title alone.

    The CV side is the opening of the redacted CV text (summary and first role titles), cut on a
    word boundary. The recipe is provisional until EXP-010 compares it with SBERT.
    """

    def document_text(self, posting: Job) -> str:
        return posting.title

    def query_text(self, cv_text: str) -> str:
        return truncate_words(cv_text, QUERY_TITLE_CHARS)
