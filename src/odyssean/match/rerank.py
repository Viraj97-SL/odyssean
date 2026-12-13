"""Cross-encoder reranker: bge-reranker-v2-m3 behind the `Reranker` protocol (FR-18, C52).

The CV and every job are first reduced to a deterministic summary of at most 512 model tokens,
counted with the model's own tokenizer: the existing text builders give the text, and the cut is
the longest word prefix that fits. The model runs from a pinned local directory (verified by
`privacy.model_fetch`) with no network and no `trust_remote_code`. `sentence_transformers` is
imported only when the model loads, so the base install never needs it; a missing package, a
model that is not installed or pickled weights raise `StageUnavailableError`, which the
orchestrator records as "reranker unavailable" (FR-22).
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from typing import Any, Final

from odyssean.config.settings import Settings
from odyssean.domain.job import Job
from odyssean.match.embedder_registry import find_installed_model
from odyssean.match.stages import StageUnavailableError
from odyssean.match.text import job_text, truncate_words

RERANKER_MODEL_ID: Final = "BAAI/bge-reranker-v2-m3"  # Apache-2.0
MAX_SUMMARY_TOKENS: Final = 512
PAIR_MAX_TOKENS: Final = 2 * MAX_SUMMARY_TOKENS + 16  # both summaries plus special tokens
PREDICT_BATCH: Final = 16
_CV_PREFILTER_CHARS: Final = 20_000  # bounds the search; the token cap does the real cutting

TokenCounter = Callable[[str], int]
Loader = Callable[[str], Any]


def truncate_to_tokens(text: str, count: TokenCounter, limit: int) -> str:
    """Whitespace-collapsed `text`, cut to the longest word prefix of at most `limit` tokens."""
    words = text.split()
    if count(" ".join(words)) <= limit:
        return " ".join(words)
    low, high = 0, len(words)  # largest `low` such that the first `low` words fit
    while low < high:
        middle = (low + high + 1) // 2
        if count(" ".join(words[:middle])) <= limit:
            low = middle
        else:
            high = middle - 1
    return " ".join(words[:low])


def job_summary(posting: Job, count: TokenCounter) -> str:
    return truncate_to_tokens(job_text(posting).text, count, MAX_SUMMARY_TOKENS)


def cv_summary(cv_text: str, count: TokenCounter) -> str:
    bounded = truncate_words(cv_text, _CV_PREFILTER_CHARS)
    return truncate_to_tokens(bounded, count, MAX_SUMMARY_TOKENS)


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


class BgeReranker:
    """Scores each job against the CV text; scores are 0..1 (sigmoid of the model logit)."""

    def __init__(self, model_id: str, model: Any) -> None:
        self.model_id = model_id
        self._model = model
        tokenizer = model.tokenizer
        self._count: TokenCounter = lambda text: len(
            tokenizer.encode(text, add_special_tokens=False)
        )

    def score(self, cv_text: str, jobs: Sequence[Job]) -> dict[str, float]:
        if not jobs:
            return {}
        cv_side = cv_summary(cv_text, self._count)
        pairs = [(cv_side, job_summary(posting, self._count)) for posting in jobs]
        raw = self._model.predict(pairs, batch_size=PREDICT_BATCH, show_progress_bar=False)
        return {posting.job_id: _clamp(value) for posting, value in zip(jobs, raw, strict=True)}


def default_loader(path: str) -> Any:
    """Load the cross-encoder from `path` only, with a sigmoid so scores fall in 0..1."""
    try:
        module = importlib.import_module("sentence_transformers")
        activation = importlib.import_module("torch.nn").Sigmoid()
    except ImportError as exc:
        raise StageUnavailableError(
            "sentence-transformers is not installed (install the `ml` extra)"
        ) from exc
    return module.CrossEncoder(
        path,
        device="cpu",
        max_length=PAIR_MAX_TOKENS,
        activation_fn=activation,
        local_files_only=True,
        trust_remote_code=False,
    )


def build_reranker(settings: Settings, *, loader: Loader | None = None) -> BgeReranker:
    """The reranker from its verified local directory; never downloads."""
    model = find_installed_model(settings, RERANKER_MODEL_ID)
    if model.weights_format == "pickle":
        raise StageUnavailableError(f"{RERANKER_MODEL_ID}: pickled weights are refused")
    return BgeReranker(RERANKER_MODEL_ID, (loader or default_loader)(str(model.path)))
