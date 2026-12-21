"""SPEC-006 FR-13: long-term recall over stored postings, dense first with a keyword fallback."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from odyssean.config.settings import Settings
from odyssean.domain.job import Job
from odyssean.match.bm25 import RetrievalHit
from odyssean.memory.recall import MAX_TOP_K, recall_similar, stored_jobs
from odyssean.storage.engine import create_db_engine
from snapshot_helpers import seed_jobs

SEED = [
    {"job_id": "j-net", "company_name": "Netco", "description": "Cisco routing and BGP"},
    {"job_id": "j-ml", "company_name": "Modelco", "description": "PyTorch model training"},
    {"job_id": "j-qa", "company_name": "Testco", "description": "Test automation Selenium"},
]


@pytest.fixture
def jobs(tmp_path: Path) -> list[Job]:
    """Three postings read back from a throwaway jobs database, as recall reads them."""
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = create_db_engine(settings)
    seed_jobs(engine, SEED)
    engine.dispose()
    return stored_jobs(settings)


class _Dense:
    model_id = "fake-dense"

    def __init__(self, order: Sequence[str]) -> None:
        self._order = list(order)
        self.calls = 0

    def retrieve(self, query: str, jobs: Sequence[Job], top_n: int) -> list[RetrievalHit]:
        self.calls += 1
        return [RetrievalHit(j, 1.0 - i / 10, i + 1) for i, j in enumerate(self._order)][:top_n]


class _Broken:
    model_id = "broken"

    def retrieve(self, query: str, jobs: Sequence[Job], top_n: int) -> list[RetrievalHit]:
        raise RuntimeError("model file missing")


def test_dense_search_is_used_when_an_embedder_is_available(jobs: list[Job]) -> None:
    """FR-13: with an embedder, recall is by vector similarity and says so."""
    dense = _Dense(["j-ml", "j-net"])

    result = recall_similar("deep learning", jobs, dense=dense, top_k=2)

    assert (result.method, result.model_id, result.searched) == ("dense", "fake-dense", 3)
    assert [(h.job_id, h.rank) for h in result.hits] == [("j-ml", 1), ("j-net", 2)]
    assert result.hits[0].company_name == "Modelco"


def test_keyword_search_is_the_fallback_without_an_embedder(jobs: list[Job]) -> None:
    """FR-13 (AC-9): no embedder means BM25 keyword search, reported as such."""
    result = recall_similar("Cisco routing", jobs, dense=None)

    assert result.method == "keyword"
    assert [h.job_id for h in result.hits] == ["j-net"]


def test_a_failing_embedder_falls_back_to_keyword_search(jobs: list[Job]) -> None:
    """FR-13: an embedder fault never loses the answer; keyword search takes over."""
    result = recall_similar("Selenium", jobs, dense=_Broken())

    assert result.method == "keyword"
    assert [h.job_id for h in result.hits] == ["j-qa"]


@pytest.mark.parametrize("query", ["", "   "])
def test_an_empty_query_recalls_nothing_and_calls_no_model(jobs: list[Job], query: str) -> None:
    dense = _Dense(["j-ml"])

    result = recall_similar(query, jobs, dense=dense)

    assert result.hits == ()
    assert dense.calls == 0


def test_an_empty_store_recalls_nothing(jobs: list[Job]) -> None:
    assert recall_similar("anything", [], dense=_Dense([])).hits == ()


def test_top_k_is_bounded(jobs: list[Job]) -> None:
    dense = _Dense(["j-ml", "j-net", "j-qa"])

    assert len(recall_similar("x", jobs, dense=dense, top_k=0).hits) == 1
    assert len(recall_similar("x", jobs, dense=dense, top_k=MAX_TOP_K * 5).hits) == 3
