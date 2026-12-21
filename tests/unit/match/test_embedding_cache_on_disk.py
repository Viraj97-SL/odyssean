"""SPEC-006 FR-13: posting vectors are kept on disk, so a second process embeds nothing again.

Only posting text goes through the disk cache. The query (redacted CV text or a search phrase)
is embedded in memory and never written, so no CV-derived vector is stored.
"""

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from fake_embedder import make_job

from odyssean.domain.job import Job
from odyssean.match.dense import DenseRetriever
from odyssean.storage.embedding_cache import DiskEmbeddingCache


class _CountingEmbedder:
    model_id = "synthetic/embedder"
    revision = "r1"
    dimension = 3
    licence = "apache-2.0"

    def __init__(self) -> None:
        self.embedded: list[str] = []

    def document_text(self, posting: Job) -> str:
        return posting.title

    def query_text(self, cv_text: str) -> str:
        return cv_text

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.embedded.extend(texts)
        return [[float(len(t)), 1.0, 0.1 + len(t) / 7] for t in texts]


def test_vectors_survive_a_new_cache_object(tmp_path: Path) -> None:
    """A second cache on the same file returns the same vectors without calling the model."""
    path = tmp_path / "cache" / "embeddings.sqlite"
    first, second = _CountingEmbedder(), _CountingEmbedder()

    stored = DiskEmbeddingCache(path).embed(first, ["network engineer", "data analyst"])
    again = DiskEmbeddingCache(path).embed(second, ["data analyst", "network engineer"])

    assert again == [stored[1], stored[0]]
    assert second.embedded == []


def test_only_new_text_is_embedded(tmp_path: Path) -> None:
    """Changed or new text is embedded; text already on disk is not."""
    path = tmp_path / "embeddings.sqlite"
    DiskEmbeddingCache(path).embed(_CountingEmbedder(), ["network engineer"])
    later = _CountingEmbedder()

    DiskEmbeddingCache(path).embed(later, ["network engineer", "qa tester"])

    assert later.embedded == ["qa tester"]


def test_another_model_revision_does_not_reuse_vectors(tmp_path: Path) -> None:
    """Vectors are keyed by model id and revision: a new revision embeds again."""
    path = tmp_path / "embeddings.sqlite"
    DiskEmbeddingCache(path).embed(_CountingEmbedder(), ["network engineer"])
    newer = _CountingEmbedder()
    newer.revision = "r2"

    DiskEmbeddingCache(path).embed(newer, ["network engineer"])

    assert newer.embedded == ["network engineer"]


def test_a_damaged_file_is_rebuilt_not_fatal(tmp_path: Path) -> None:
    """A cache file that is not a database is replaced; the run still gets its vectors."""
    path = tmp_path / "embeddings.sqlite"
    path.write_bytes(b"not a database")
    embedder = _CountingEmbedder()

    vectors = DiskEmbeddingCache(path).embed(embedder, ["network engineer"])

    assert len(vectors) == 1
    assert embedder.embedded == ["network engineer"]


def test_the_query_is_never_written_to_disk(tmp_path: Path) -> None:
    """The retriever stores posting vectors only; the query text's vector stays in memory."""
    path = tmp_path / "embeddings.sqlite"
    jobs = [
        make_job("j1", "Network Engineer", "Runs the office network."),
        make_job("j2", "Data Analyst", "Builds reports."),
    ]

    DenseRetriever(_CountingEmbedder(), DiskEmbeddingCache(path)).retrieve("my cv text", jobs, 2)

    with sqlite3.connect(path) as con:
        rows = con.execute("select count(*) from embedding").fetchone()
    assert rows == (2,)
