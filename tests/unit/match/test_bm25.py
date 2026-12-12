"""FR-16, C47: BM25 retrieval with deterministic ties, built over the filtered candidate set."""

from datetime import UTC, datetime
from typing import Any

import pytest

from atalanta.domain.job import Job, Skill
from atalanta.match.bm25 import Bm25Index, Bm25MissingError, build_job_index

pytest.importorskip("bm25s")

NOW = datetime(2026, 12, 1, tzinfo=UTC)
DOCS = [
    ("j-ml", "Machine learning engineer: PyTorch, Python, model serving"),
    ("j-data", "Data analyst: SQL, dashboards, Excel reporting"),
    ("j-ai", "AI engineer building retrieval augmented generation with Python and PyTorch"),
    ("j-chef", "Head chef for a busy London restaurant"),
]


def _job(job_id: str, title: str, description: str, skills: tuple[str, ...] = ()) -> Job:
    data: dict[str, Any] = {
        "job_id": job_id,
        "source": "fake",
        "source_job_id": job_id,
        "source_url": f"https://example.org/{job_id}",
        "title": title,
        "company_name": "Acme",
        "company_norm": "acme",
        "location_raw": "London",
        "work_model": "hybrid",
        "employment_type": "full_time",
        "description_text": description,
        "truncated": False,
        "description_hash": "h",
        "salary_source": "none",
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "skills": [Skill(label=s) for s in skills],
        "dedup_cluster_id": job_id,
        "is_canonical": True,
        "enrichment_version": "rules-1",
        "provenance": {},
        "pii_stripped": True,
    }
    return Job(**data)


def test_deterministic_ties() -> None:
    """FR-16: equal scores order by job_id, whatever the input order of the corpus."""
    same = "Python machine learning engineer with PyTorch"
    docs = [(f"job-{n:02d}", same) for n in range(12)]
    expected = [f"job-{n:02d}" for n in range(12)]
    orders = [docs, docs[::-1], docs[5:] + docs[:5], docs[::2] + docs[1::2]]
    for order in orders:
        hits = Bm25Index.build(order).search("python pytorch engineer", top_k=12)
        assert [h.job_id for h in hits] == expected
        assert [h.rank for h in hits] == list(range(1, 13))


def test_relevant_documents_rank_first_and_scores_descend() -> None:
    hits = Bm25Index.build(DOCS).search("python pytorch machine learning", top_k=10)
    assert [h.job_id for h in hits][:2] == ["j-ml", "j-ai"]
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_documents_without_a_matching_term_are_not_returned() -> None:
    hits = Bm25Index.build(DOCS).search("restaurant chef", top_k=10)
    assert [h.job_id for h in hits] == ["j-chef"]


def test_top_k_limits_and_empty_cases_return_nothing() -> None:
    index = Bm25Index.build(DOCS)
    assert len(index.search("python", top_k=1)) == 1
    assert index.search("python", top_k=0) == []
    assert index.search("   ", top_k=5) == []
    assert index.search("zzzunknownterm", top_k=5) == []
    assert Bm25Index.build([]).search("python", top_k=5) == []


def test_duplicate_job_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        Bm25Index.build([("a", "one"), ("a", "two")])


def test_index_covers_only_the_filtered_set() -> None:
    """FR-16: the index holds exactly the jobs it was built from (the post-filter candidates)."""
    ml = _job("j1", "ML Engineer", "Build PyTorch models", ("PyTorch",))
    chef = _job("j2", "Chef", "Cook for a restaurant")
    index = build_job_index([ml, chef])
    assert index.size == 2
    assert [h.job_id for h in index.search("pytorch", top_k=5)] == ["j1"]
    assert build_job_index([chef]).search("pytorch", top_k=5) == []


def test_missing_bm25s_raises_a_typed_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-22: a missing `ml` extra is a typed error that the stage reports as unavailable."""

    def _missing(name: str) -> object:
        raise ImportError(name)

    monkeypatch.setattr("importlib.import_module", _missing)
    with pytest.raises(Bm25MissingError):
        Bm25Index.build(DOCS)
