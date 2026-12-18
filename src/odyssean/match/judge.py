"""LLM judge for the top of the ranking (FR-20, FR-28, C55; threats T-05, T-37).

Optional and off by default (`matching.llm_judge_enabled`). It implements the `Judge` stage
protocol. The model sees only the redacted `ScoringView` text and the posting text, both inside
one fenced data block, and every prompt goes through the `GatedLLMClient` (consent, redaction
gate, call cap). The answer must be one JSON object `{"score": n}`; the score is clamped to
0..1 and anything else leaves that job unjudged. If the client is disabled, refused or blocked
the outcome is `skipped` or `degraded` with a reason and the run goes on. When the call cap is
reached the remaining jobs are reported as capped (`unjudged_cost_cap`). Scores are cached by
content hash, so unchanged inputs never reach the model twice (NFR-5).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final, Protocol

from pydantic import BaseModel, ConfigDict, Field

from odyssean.domain.job import Job
from odyssean.llm.structured import StructuredOutputError, parse_structured
from odyssean.llm.sync import run_sync
from odyssean.match.stages import JudgeOutcome
from odyssean.match.text import content_hash, cv_text, job_text
from odyssean.privacy.call import CallResult, guarded_complete
from odyssean.privacy.fence import SECURITY_NOTICE, data_block
from odyssean.privacy.llm import GatedLLMClient
from odyssean.profile.models import ScoringView
from odyssean.prompts.loader import load_prompt

PROMPT_VERSION: Final = "judge-v1"
# The answer is a few tokens, but thinking models (Gemini 3.x) spend output tokens on thinking
# first: measured 77 to 243 on gemini-3.8-flash for judge prompts, so 50 cut answers off.
MAX_OUTPUT_TOKENS: Final = 1024
CAP_REASON: Final = "judge stopped at the LLM call or cost cap"
INVALID_REASON: Final = "judge output did not match the schema"
JUDGE_PROMPT_NAME: Final = "judge"
JUDGE_PROMPT_VERSION: Final = 1
_PROMPT: Final = load_prompt(JUDGE_PROMPT_NAME, JUDGE_PROMPT_VERSION)


class JudgeAnswer(BaseModel):
    """The only shape the judge may answer with; range is enforced by clamping, not trust."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    score: float = Field(allow_inf_nan=False)


def clamp_score(value: float) -> float:
    return min(1.0, max(0.0, value))


class ScoreCache(Protocol):
    """Content-hash to score; a dict in memory or `PersistentJudgeCache` in the CV store."""

    def __contains__(self, key: str, /) -> bool: ...

    def __getitem__(self, key: str, /) -> float: ...

    def __setitem__(self, key: str, score: float, /) -> None: ...


class LLMJudge:
    """`Judge` over a `GatedLLMClient`; keeps a content-hash cache of scores."""

    def __init__(self, client: GatedLLMClient, cache: ScoreCache | None = None) -> None:
        self._client = client
        self._cache: ScoreCache = {} if cache is None else cache
        self.model_id = f"llm-judge:{client.name}:{PROMPT_VERSION}"

    def judge(self, view: ScoringView, jobs: Sequence[Job]) -> JudgeOutcome:
        return run_sync(lambda: self._judge(view, jobs))

    async def _judge(self, view: ScoringView, jobs: Sequence[Job]) -> JudgeOutcome:
        view_text = cv_text(view).text
        scores: dict[str, float] = {}
        calls, cost, invalid = 0, 0.0, 0
        for posting in jobs:
            text = job_text(posting)
            key = content_hash(f"{self.model_id}|{content_hash(view_text)}|{text.content_hash}")
            if key in self._cache:
                scores[posting.job_id] = self._cache[key]
                continue
            result = await guarded_complete(
                self._client,
                _prompt(view_text, text.text),
                max_output_tokens=MAX_OUTPUT_TOKENS,
                prompt_hash=JUDGE_PROMPT_HASH,
            )
            if result.text is None:
                return _stopped(result, scores, calls, cost)
            calls, cost = calls + 1, round(cost + result.cost_usd, 6)
            score = _score(result.text)
            if score is None:
                invalid += 1
                continue
            self._cache[key] = scores[posting.job_id] = score
        if invalid and not scores:
            return JudgeOutcome({}, calls, cost, "degraded", INVALID_REASON)
        return JudgeOutcome(scores, calls, cost)


def _prompt(view_text: str, posting_text: str) -> str:
    data = data_block({"candidate": view_text, "job": {"posting": posting_text}})
    return _PROMPT.text.format(notice=SECURITY_NOTICE, data=data)


JUDGE_PROMPT_HASH: Final = _PROMPT.sha256


def build_judge_prompt(view_text: str, posting_text: str) -> str:
    """The judge prompt for one candidate text and one posting text (used by the EXP harness)."""
    return _prompt(view_text, posting_text)


def parse_judge_score(text: str) -> float | None:
    """The clamped 0..1 score of a judge answer, or None when it is not valid."""
    return _score(text)


def _score(text: str) -> float | None:
    try:
        answer = parse_structured(text, JudgeAnswer)
    except StructuredOutputError:
        return None
    return clamp_score(answer.score) if math.isfinite(answer.score) else None


def _stopped(result: CallResult, scores: dict[str, float], calls: int, cost: float) -> JudgeOutcome:
    reason = CAP_REASON if result.capped else result.reason
    status = "degraded" if result.capped else result.status
    return JudgeOutcome(
        scores, calls, cost, status if status != "ok" else "degraded", reason, result.capped
    )
