"""FR-18 (AC-18), C52: reranker summaries, token caps, adapter wiring and unavailable handling."""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fake_embedder import make_job

from odyssean.config.settings import MatchingSettings, Settings
from odyssean.match.rerank import (
    MAX_SUMMARY_TOKENS,
    BgeReranker,
    build_reranker,
    cv_summary,
    job_summary,
    truncate_to_tokens,
)
from odyssean.match.services import build_match_services
from odyssean.match.stages import Reranker, StageUnavailableError
from odyssean.privacy.model_fetch import FetchEntry, FetchFile, fetch_model

BGE_ID = "BAAI/bge-reranker-v2-m3"
WEIGHTS = b"synthetic reranker weights"


class _Tokenizer:
    """Two tokens per word: stricter than whitespace counting, like a subword tokenizer."""

    def encode(self, text: str, add_special_tokens: bool = True) -> list[int]:
        return [0] * (2 * len(text.split()))


class _FakeCrossEncoder:
    """Scores a pair by the word overlap of its two sides; records what it was given."""

    tokenizer = _Tokenizer()

    def __init__(self) -> None:
        self.pairs: list[tuple[str, str]] = []

    def predict(self, pairs: Sequence[tuple[str, str]], **_: Any) -> list[float]:
        self.pairs = list(pairs)
        return [len(set(a.casefold().split()) & set(b.casefold().split())) / 10.0 for a, b in pairs]


def _count(text: str) -> int:
    return len(_Tokenizer().encode(text))


def test_summaries_under_512_tokens_and_truncation_deterministic() -> None:
    """AC-18: CV and job summaries never exceed 512 model tokens and cut the same way each time."""
    long_description = " ".join(f"word{i}" for i in range(2_000))
    posting = make_job("j1", "ML engineer", long_description, skills=["PyTorch"])
    cv = " ".join(f"cvword{i}" for i in range(5_000))
    job_a, job_b = job_summary(posting, _count), job_summary(posting, _count)
    cv_a, cv_b = cv_summary(cv, _count), cv_summary(cv, _count)
    assert job_a == job_b
    assert cv_a == cv_b
    assert _count(job_a) <= MAX_SUMMARY_TOKENS
    assert _count(cv_a) <= MAX_SUMMARY_TOKENS
    assert job_a.startswith("ML engineer")  # the title, the most informative part, survives
    # the CV cut is as long as it can be: one more word would break the cap
    assert _count(cv_a) >= MAX_SUMMARY_TOKENS - 2


def test_short_text_is_kept_whole_with_whitespace_collapsed() -> None:
    assert truncate_to_tokens("a  b\n c", _count, 512) == "a b c"
    assert truncate_to_tokens("", _count, 512) == ""


def test_truncation_never_splits_a_word_and_handles_a_zero_limit() -> None:
    text = "alpha beta gamma delta"
    assert truncate_to_tokens(text, _count, 5) == "alpha beta"
    assert truncate_to_tokens(text, _count, 1) == ""


def test_reranker_scores_each_job_in_range_and_is_deterministic() -> None:
    model = _FakeCrossEncoder()
    reranker: Reranker = BgeReranker(BGE_ID, model)
    jobs = [
        make_job("j2", "Chef", "bake bread"),
        make_job("j1", "ML engineer", "pytorch models pytorch " * 30),
    ]
    first = reranker.score("pytorch engineer models", jobs)
    assert set(first) == {"j1", "j2"}
    assert all(0.0 <= v <= 1.0 for v in first.values())
    assert first["j1"] > first["j2"]
    assert reranker.score("pytorch engineer models", jobs) == first
    assert all(_count(side) <= MAX_SUMMARY_TOKENS for pair in model.pairs for side in pair)
    assert reranker.model_id == BGE_ID


def test_out_of_range_model_scores_are_clamped() -> None:
    class _Wild(_FakeCrossEncoder):
        def predict(self, pairs: Sequence[tuple[str, str]], **_: Any) -> list[float]:
            return [7.5, -3.0][: len(pairs)]

    jobs = [make_job("a", "A", "x"), make_job("b", "B", "y")]
    assert BgeReranker(BGE_ID, _Wild()).score("cv", jobs) == {"a": 1.0, "b": 0.0}


def test_no_jobs_scores_nothing() -> None:
    assert BgeReranker(BGE_ID, _FakeCrossEncoder()).score("cv", []) == {}


class _Transport:
    def download(self, url: str, destination: Path) -> None:
        destination.write_bytes(WEIGHTS)


def _install(settings: Settings, weights_format: str = "safetensors") -> None:
    entry = FetchEntry(
        model_id=BGE_ID,
        revision="rev-pinned",
        licence="Apache-2.0",
        weights_format=weights_format,
        base_url="https://example.org/models",
        files=[FetchFile(name="model.safetensors", sha256=hashlib.sha256(WEIGHTS).hexdigest())],
    )
    fetch_model(settings, entry, transport=_Transport())


def test_build_reranker_needs_an_installed_pinned_model(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    with pytest.raises(StageUnavailableError, match="not installed"):
        build_reranker(settings, loader=lambda path: _FakeCrossEncoder())
    _install(settings)
    reranker = build_reranker(settings, loader=lambda path: _FakeCrossEncoder())
    assert reranker.model_id == BGE_ID


def test_pickled_reranker_weights_are_refused(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    _install(settings, "pickle")
    with pytest.raises(StageUnavailableError, match="pickle"):
        build_reranker(settings, loader=lambda path: _FakeCrossEncoder())


def test_missing_package_is_a_missing_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    _install(settings)
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(StageUnavailableError, match="sentence-transformers"):
        build_reranker(settings)


def test_services_leave_the_reranker_empty_when_it_cannot_load(tmp_path: Path) -> None:
    """Default settings ask for bge, but with no model installed the stage stays unavailable."""
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert build_match_services(settings).reranker is None


def test_reranker_none_never_builds_one(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None, data_dir=tmp_path, matching=MatchingSettings(reranker="none")
    )
    _install(settings)
    assert build_match_services(settings).reranker is None


@pytest.mark.slow
def test_real_bge_reranker_scores(tmp_path: Path) -> None:
    """Needs the `ml` extra and an installed, pinned model; skipped otherwise."""
    pytest.importorskip("sentence_transformers")
    try:
        reranker = build_reranker(Settings(_env_file=None))
    except StageUnavailableError as exc:
        pytest.skip(str(exc))
    jobs = [
        make_job("ml", "ML engineer", "train and deploy pytorch models"),
        make_job("chef", "Pastry chef", "bake bread and cakes"),
    ]
    scores = reranker.score("machine learning engineer with pytorch experience", jobs)
    assert scores["ml"] > scores["chef"]
