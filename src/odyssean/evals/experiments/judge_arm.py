"""The judge arms of EXP-021: the shipped judge prompt over every graded CV-posting pair (FR-19).

The prompt, the clamped-score parsing and the call cap are those of `match.judge`; only the
pairing is new. An answer that is not a valid score counts as grade 0 and is counted, never
dropped, so an unreliable judge cannot look better by refusing hard cases. `ReadThroughClient`
lets a live run reuse recordings that already exist (for example from EXP-019) and pay only for
the pairs that have none.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Final

from odyssean.evals.experiments.retrieval_arms import CompletionClient, candidate_job
from odyssean.evals.judge_calibration import score_to_grade
from odyssean.evals.pair_set import PairSet
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import RecordingMissError
from odyssean.llm.sync import run_sync
from odyssean.match.judge import (
    JUDGE_PROMPT_HASH,
    MAX_OUTPUT_TOKENS,
    build_judge_prompt,
    parse_judge_score,
)
from odyssean.match.text import job_text

JUDGE_ARM_NAMES: Final = ("judge", "judge_cross")
INVALID_GRADE: Final = 0


@dataclass(frozen=True)
class JudgedPair:
    query_id: str
    job_id: str
    human: int
    judge: int
    valid: bool
    cost_usd: float


class ReadThroughClient:
    """Replay what is recorded; call the live client only for the misses."""

    def __init__(self, replay: CompletionClient, live: CompletionClient) -> None:
        self._replay = replay
        self._live = live

    @property
    def name(self) -> str:
        return self._live.name

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        try:
            return await self._replay.complete(prompt, max_output_tokens=max_output_tokens)
        except RecordingMissError:
            return await self._live.complete(prompt, max_output_tokens=max_output_tokens)


async def _complete(client: CompletionClient, prompt: str) -> LLMResponse:
    return await client.complete(prompt, max_output_tokens=MAX_OUTPUT_TOKENS)


def judge_pairs(pairs: PairSet, client: CompletionClient) -> list[JudgedPair]:
    """One judge call per graded pair, in file order."""
    judged: list[JudgedPair] = []
    for query in pairs.queries:
        for cand in query.candidates:
            posting = job_text(candidate_job(cand)).text
            prompt = build_judge_prompt(query.cv_text, posting)
            response = run_sync(partial(_complete, client, prompt))
            score = parse_judge_score(response.text)
            judged.append(
                JudgedPair(
                    query.query_id,
                    cand.job_id,
                    cand.grade,
                    INVALID_GRADE if score is None else score_to_grade(score),
                    score is not None,
                    response.cost_usd,
                )
            )
    return judged


def judge_prompt_hashes() -> dict[str, str]:
    return {"judge": JUDGE_PROMPT_HASH}
