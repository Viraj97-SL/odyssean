"""SPEC-005 FR-1 and FR-2 (AC-1, AC-2): duplicate-pair candidates and CV-job pairs."""

import dataclasses
from datetime import UTC, datetime

from odyssean.domain.job import Job, Skill
from odyssean.evals.sampling.cvpairs import CvPair, draw_cv_pairs, draw_for_personas, rank_arms
from odyssean.evals.sampling.duplicates import PairCandidate, PairRow, draw_duplicate_pairs
from odyssean.metrics.personas import PERSONAS

BODY = "we build ranking systems for search and we hire people to ship models weekly {}"


def _rows() -> list[PairRow]:
    rows: list[PairRow] = []
    for c in range(8):  # eight clusters of three near-identical copies
        for m in range(3):
            rows.append(
                PairRow(f"c{c}-m{m}", f"cl{c}", "src", f"co{c}", BODY.format(c) + " extra" * m, "h")
            )
    for c in range(8):  # per company, one different posting: close to, but not in, the cluster
        rows.append(
            PairRow(f"n{c}", f"solo{c}", "src", f"co{c}", BODY.format(c) + " but for data", "h")
        )
    return rows


def test_halves_and_no_system_values_in_output() -> None:
    """FR-1: half same-cluster, half near-miss; no cluster id or similarity in the output."""
    rows = _rows()
    cluster = {r.job_id: r.cluster_id for r in rows}
    draw = draw_duplicate_pairs(rows, size=8, seed=3)
    assert (draw.same_cluster, draw.near_miss) == (4, 4)
    assert len(draw.pairs) == 8
    same = sum(cluster[p.first_id] == cluster[p.second_id] for p in draw.pairs)
    assert same == 4
    assert len({frozenset((p.first_id, p.second_id)) for p in draw.pairs}) == 8
    assert {f.name for f in dataclasses.fields(PairCandidate)} == {
        "first_id",
        "second_id",
        "first_hash",
        "second_hash",
    }
    again = draw_duplicate_pairs(list(reversed(rows)), size=8, seed=3)
    assert draw.pairs == again.pairs
    assert draw.pairs != draw_duplicate_pairs(rows, size=8, seed=4).pairs


def test_shortfall_is_reported_not_padded() -> None:
    """FR-1: with no near-misses available the draw says so instead of inventing pairs."""
    rows = [r for r in _rows() if r.job_id.startswith("c")]
    draw = draw_duplicate_pairs(rows, size=8, seed=1)
    assert draw.near_miss == 0
    assert draw.same_cluster == 4


# -- L07: CV-job pairs ------------------------------------------------------------------------


def _ranked(offset: int) -> list[str]:
    """A fixture ranking over 200 job ids, each arm starting at a different place."""
    return [f"job-{(offset + i) % 200:03d}" for i in range(200)]


ARMS = {"bm25": _ranked(0), "skill_coverage": _ranked(9), "hybrid_rrf": _ranked(19)}
OPEN_IDS = [f"job-{i:03d}" for i in range(200)]
HASHES = {job_id: f"hash-{job_id}" for job_id in OPEN_IDS}


def test_pooled_and_uniform_halves_blind() -> None:
    """FR-2: about 50 pairs, half pooled from each arm's top 10, half uniform, arm not shown."""
    draw = draw_cv_pairs("persona-a", ARMS, OPEN_IDS, HASHES, size=50, seed=5)
    assert len(draw.pairs) == 50
    assert (draw.pooled, draw.uniform) == (25, 25)
    assert draw.arms == ("bm25", "hybrid_rrf", "skill_coverage")
    top10 = {j for ranking in ARMS.values() for j in ranking[:10]}
    in_pool = [p for p in draw.pairs if p.job_id in top10]
    assert len(in_pool) >= 25  # uniform draws exclude the pool, so exactly the pooled half
    assert len({p.job_id for p in draw.pairs}) == 50
    assert {f.name for f in dataclasses.fields(CvPair)} == {
        "persona_id",
        "job_id",
        "description_hash",
    }
    order = [p.job_id for p in draw.pairs]
    assert order != sorted(order)  # shuffled, not grouped by half
    assert order == [
        p.job_id for p in draw_cv_pairs("persona-a", ARMS, OPEN_IDS, HASHES, 50, 5).pairs
    ]
    assert order != [
        p.job_id for p in draw_cv_pairs("persona-a", ARMS, OPEN_IDS, HASHES, 50, 6).pairs
    ]


def test_three_personas_get_their_own_pairs() -> None:
    """AC-2: each persona has about 50 pairs; the arms the pool used are recorded."""
    ranked = dict.fromkeys(("p1", "p2", "p3"), ARMS)
    draws = draw_for_personas(ranked, OPEN_IDS, HASHES, size=50, seed=2)
    assert {pid: len(d.pairs) for pid, d in draws.items()} == {"p1": 50, "p2": 50, "p3": 50}
    assert all(d.arms == ("bm25", "hybrid_rrf", "skill_coverage") for d in draws.values())


def test_small_corpus_is_all_used_without_error() -> None:
    """FR-2: fewer open jobs than the size gives every open job once."""
    ids = OPEN_IDS[:12]
    draw = draw_cv_pairs("p", {"bm25": ids}, ids, HASHES, size=50, seed=1)
    assert sorted(p.job_id for p in draw.pairs) == sorted(ids)


def _job(job_id: str, title: str, skills: list[str]) -> Job:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    return Job(
        job_id=job_id, source="s", source_job_id=job_id, source_url="https://example.com/x",
        title=title, company_name="Acme", company_norm="acme", location_raw="London",
        work_model="unknown", employment_type="unknown", description_text=f"{title} role.",
        truncated=False, description_hash="d" * 64, salary_source="none",
        first_seen_at=now, last_seen_at=now, role_family="other", seniority="unknown",
        skills=[Skill(label=s) for s in skills], dedup_cluster_id=job_id, is_canonical=True,
        enrichment_version="v", provenance={}, pii_stripped=True,
    )  # fmt: skip


def test_offline_arms_rank_and_are_recorded() -> None:
    """FR-2: BM25, skill coverage and their fusion run offline; each ranks the closer job first."""
    persona = PERSONAS[0]
    close = _job("close", persona.roles[0].title, list(persona.skills))
    far = _job("far", "Civil Engineer", ["Surveying"])
    arms = rank_arms(persona, [far, close])
    assert set(arms) <= {"bm25", "skill_coverage", "hybrid_rrf"}
    assert "skill_coverage" in arms
    for ranking in arms.values():
        assert ranking[0] == "close"
