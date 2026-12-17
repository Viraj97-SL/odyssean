"""FR-16, FR-21, NFR-1: the EXP-019 arm runner on a small synthetic pair set (no models, no net)."""

import hashlib
import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from odyssean.config.settings import Settings
from odyssean.domain.job import Job
from odyssean.evals.experiments.retrieval_arms import ARM_NAMES, Backends, default_backends
from odyssean.evals.experiments.run import RunRefusedError
from odyssean.evals.manifest import RunManifest
from odyssean.evals.pair_set import (
    PairCandidate,
    PairQuery,
    PairSet,
    PairSetError,
    load_pair_set,
)
from odyssean.evals.retrieval_report import build_report
from odyssean.evals.retrieval_runner import run_retrieval_arm
from odyssean.evals.retrieval_stats import paired_difference, percentile, query_ndcg
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import RecordingClient, RecordingStore
from odyssean.match.text import job_text

RESAMPLES = 200
WORD = re.compile(r"\w+")
TOPICS = {
    "nlp": "nlp transformers tokenizer bert text",
    "vision": "vision convolution image detection camera",
    "data": "sql warehouse pipeline airflow etl",
    "ops": "kubernetes deployment monitoring docker ci",
}


def _pair_set() -> PairSet:
    """Synthetic: each query wants one topic; its grade-3 posting shares that topic's words."""
    queries = []
    names = list(TOPICS)
    for q in range(12):
        want = names[q % 4]
        cands = []
        for i, topic in enumerate(names):
            grade = 3 if topic == want else (1 if i == (q + 1) % 4 else 0)
            noise = f"role {q} {i} generic team"
            cands.append(
                PairCandidate(
                    job_id=f"q{q}-j{i}",
                    title=f"{topic} engineer",
                    text=f"{TOPICS[topic]} {noise}",
                    grade=grade,
                )
            )
        queries.append(
            PairQuery(query_id=f"q{q}", cv_text=f"experienced in {TOPICS[want]}", candidates=cands)
        )
    return PairSet(queries=queries)


class _Embedder:
    model_id = "fake/bow"
    revision = "r1"
    dimension = 64
    licence = "MIT"

    def document_text(self, posting: Job) -> str:
        return job_text(posting).text

    def query_text(self, cv_text: str) -> str:
        return cv_text

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dimension
            for word in WORD.findall(text.casefold()):
                digest = hashlib.sha256(word.encode()).digest()
                vec[digest[0] % self.dimension] += 1.0
            out.append(vec)
        return out


class _Reranker:
    model_id = "fake/overlap-reranker"

    def score(self, cv_text: str, jobs: Sequence[Job]) -> dict[str, float]:
        cv = set(WORD.findall(cv_text.casefold()))
        return {
            j.job_id: len(cv & set(WORD.findall(job_text(j).text.casefold()))) / 10 for j in jobs
        }


class _Inner:
    name = "stub-judge"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        # the stub "judge" likes postings that mention the CV's first topic word, from the prompt
        score = 0.9 if "nlp" in prompt.casefold() else 0.4
        return LLMResponse(
            text=f'{{"score": {score}}}', input_tokens=100, output_tokens=5, cost_usd=0.0002
        )


def _client(store: Path, mode: str) -> RecordingClient:
    return RecordingClient(
        store=RecordingStore(store),
        provider="stub",
        model="stub-1",
        mode=mode,  # type: ignore[arg-type]
        inner=_Inner() if mode == "record" else None,
    )


def _backends(client: RecordingClient | None) -> Backends:
    return Backends(lambda _name: _Embedder(), lambda: _Reranker(), client)


def _manifest(arm: str):  # type: ignore[no-untyped-def]
    def make(models: dict[str, str], prompts: dict[str, str]) -> RunManifest:
        return RunManifest(
            experiment="EXP-019", arm=arm, git_commit="c" * 40, dirty=False, uv_lock_hash="l" * 64,
            python="3.12", os="test", hardware_class="test-hw", seeds={"bootstrap": 1},
            data_hashes={"pairs": "p" * 64}, models=models, prompt_hashes=prompts,
            command="test", exp_blob_hash="e" * 40, decision_rule_hash="d" * 64,
        )  # fmt: skip

    return make


def _run_all(backends: Backends) -> list:  # type: ignore[type-arg]
    pairs = _pair_set()
    return [
        run_retrieval_arm(a, pairs, backends, _manifest(a), seed=7, resamples=RESAMPLES)
        for a in ARM_NAMES
    ]


def test_six_arms_intervals_paired(tmp_path: Path) -> None:
    """FR-16: six arms, nDCG@10 with intervals, paired differences to BM25 and the best arm."""
    pytest.importorskip("bm25s", reason="the BM25 arm needs the ml extra")
    records = _run_all(_backends(_client(tmp_path / "rec", "record")))
    assert [r.manifest.arm for r in records] == list(ARM_NAMES)
    assert all(r.outcome.status == "ok" for r in records)
    report = build_report("EXP-019", records, seed=7, resamples=RESAMPLES)
    assert [row.arm for row in report.rows] == list(ARM_NAMES)
    for row in report.rows:
        assert row.ndcg is not None
        assert 0.0 <= row.ndcg.low <= row.ndcg.value <= row.ndcg.high <= 1.0
        assert row.ndcg.n == 12
    bm25 = report.rows[0]
    assert bm25.vs_bm25 is None
    assert all(row.vs_bm25 is not None for row in report.rows[1:])
    assert report.best_deterministic in ARM_NAMES[:5]
    best_row = next(r for r in report.rows if r.arm == report.best_deterministic)
    assert best_row.vs_best_deterministic is None
    others = [r for r in report.rows if r.arm != report.best_deterministic]
    assert all(r.vs_best_deterministic is not None for r in others)
    judge = records[-1]
    assert judge.manifest.prompt_hashes["judge"]
    assert "reranker" in judge.manifest.models


def test_rerun_from_recordings_gives_identical_numbers(tmp_path: Path) -> None:
    """FR-15: replaying the recorded judge answers reproduces every per-query number."""
    pytest.importorskip("bm25s", reason="the BM25 arm needs the ml extra")
    store = tmp_path / "rec"
    first = _run_all(_backends(_client(store, "record")))
    second = _run_all(_backends(_client(store, "replay")))
    assert [r.outcome.per_query for r in first] == [r.outcome.per_query for r in second]
    stable = {"ndcg_at_10", "cost_usd_per_1000_queries", "llm_calls_per_1000_queries"}
    for a, b in zip(first, second, strict=True):
        assert [m for m in a.outcome.metrics if m.name in stable] == [
            m for m in b.outcome.metrics if m.name in stable
        ]  # latency and CPU time are measurements, so they differ between runs


def test_missing_recording_refuses_the_judge_arm(tmp_path: Path) -> None:
    """FR-13, FR-15: replay without a recording aborts; it is never turned into a skip."""
    pytest.importorskip("bm25s", reason="the BM25 arm needs the ml extra")
    backends = _backends(_client(tmp_path / "empty", "replay"))
    with pytest.raises(RunRefusedError, match="recording"):
        run_retrieval_arm(
            "hybrid_rerank_judge", _pair_set(), backends, _manifest("hybrid_rerank_judge"),
            seed=7, resamples=RESAMPLES,
        )  # fmt: skip


def test_models_not_pinned_are_skipped_with_a_typed_reason(tmp_path: Path) -> None:
    """FR-16: with nothing installed the torch arms are skipped, never downloaded; BM25 runs."""
    pytest.importorskip("bm25s", reason="the BM25 arm needs the ml extra")
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    backends = default_backends(settings, judge_client=None)
    pairs = _pair_set()
    records = {
        a: run_retrieval_arm(a, pairs, backends, _manifest(a), seed=7, resamples=RESAMPLES)
        for a in ARM_NAMES
    }
    assert records["bm25"].outcome.status == "ok"
    for arm in ARM_NAMES[1:]:
        assert records[arm].outcome.status == "skipped"
        assert (records[arm].outcome.reason or "").startswith("model unavailable: ")
    report = build_report("EXP-019", list(records.values()), seed=7, resamples=RESAMPLES)
    assert [row.arm for row in report.rows] == list(ARM_NAMES)
    assert report.best_deterministic == "bm25"
    assert report.rows[1].ndcg is None


def test_arms_without_a_record_still_appear(tmp_path: Path) -> None:
    """FR-21: an arm nobody ran has a row that says so."""
    report = build_report("EXP-019", [], seed=7, resamples=RESAMPLES)
    assert [r.status for r in report.rows] == ["not run"] * 6


def test_pair_set_validation_and_hash(tmp_path: Path) -> None:
    """FR-16: grades are 0..3, ids unique, and the file hash is the SHA-256 of its bytes."""
    path = tmp_path / "pairs.json"
    path.write_text(_pair_set().model_dump_json(), encoding="utf-8")
    loaded, digest = load_pair_set(path)
    assert loaded == _pair_set()
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_text(path.read_text(encoding="utf-8").replace('"grade":3', '"grade":4', 1))
    with pytest.raises(PairSetError):
        load_pair_set(path)
    with pytest.raises(PairSetError):
        load_pair_set(tmp_path / "missing.json")


def test_statistics_known_values() -> None:
    """FR-16: nDCG of a perfect and a reversed ranking; paired difference and percentiles."""
    query = _pair_set().queries[0]
    perfect = [c.job_id for c in sorted(query.candidates, key=lambda c: -c.grade)]
    assert query_ndcg(query, perfect) == pytest.approx(1.0)
    worst = list(reversed(perfect))
    assert query_ndcg(query, worst) < 1.0  # type: ignore[operator]
    diff = paired_difference([0.9, 0.8, 0.7, 0.9], [0.5, 0.5, 0.5, 0.5], seed=1, resamples=200)
    assert diff.value == pytest.approx(0.325)
    assert diff.low > 0
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50) == 5
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10


def test_latency_and_cost_fields(tmp_path: Path) -> None:
    """FR-16, NFR-8: p50/p95 latency, cost and compute proxy per 1,000 queries, with intervals."""
    pytest.importorskip("bm25s", reason="the BM25 arm needs the ml extra")
    ticks = iter(
        t for i in range(12) for t in (float(i), float(i) + (i + 1) / 1000)
    )  # query i takes (i + 1) ms
    cpu = iter(t for i in range(12) for t in (float(i), float(i) + 0.002))  # 2 ms CPU per query
    backends = _backends(_client(tmp_path / "rec", "record"))
    record = run_retrieval_arm(
        "hybrid_rerank_judge", _pair_set(), backends, _manifest("hybrid_rerank_judge"),
        seed=7, resamples=RESAMPLES, clock=lambda: next(ticks), cpu_clock=lambda: next(cpu),
    )  # fmt: skip
    metrics = {m.name: m for m in record.outcome.metrics}
    p50, p95 = metrics["latency_p50_ms"], metrics["latency_p95_ms"]
    assert p50.value == pytest.approx(6.0)
    assert p95.value == pytest.approx(12.0)
    for m in (p50, p95):
        assert m.ci_low is not None
        assert m.ci_high is not None
        assert m.ci_low <= (m.value or 0) <= m.ci_high
        assert m.n == 12
    cost = metrics["cost_usd_per_1000_queries"]
    assert cost.value == pytest.approx(1000 * 4 * 0.0002)  # four judged postings per query
    assert metrics["cpu_seconds_per_1000_queries"].value == pytest.approx(2.0)
    assert metrics["llm_calls_per_1000_queries"].value == pytest.approx(4000.0)
    assert record.manifest.hardware_class == "test-hw"
    report = build_report("EXP-019", [record], seed=7, resamples=RESAMPLES)
    row = next(r for r in report.rows if r.arm == "hybrid_rerank_judge")
    assert row.latency_p95_ms is not None
    assert row.latency_p95_ms.value == pytest.approx(12.0)
    assert row.cost_per_1000 is not None
    assert row.cost_per_1000.value == pytest.approx(0.8)
    assert report.hardware_class == "test-hw"
