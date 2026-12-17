"""Cap enforcement probe for EXP-022 metric 7: does a looping run end typed with a transcript?

Each cap gets a model that never stops calling a tool and a spec whose only tight bound is that
cap. A cap passes when the run ends `cap_reached` naming that cap and leaves a transcript that
closes with a `final` record. Stub models only: no network, no recording.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Final

from odyssean.agents.conformance import LOOP_CALL, RuntimeFactory, _registry, _Script, _spec
from odyssean.agents.runtime import CapName, RunCaps
from odyssean.agents.transcript import read_transcript
from odyssean.llm.protocol import LLMResponse

WALL_SECONDS: Final = 0.05
SLOW_REPLY_SECONDS: Final = 0.5
LOOSE: Final = 99
CAP_CASES: Final[dict[CapName, RunCaps]] = {
    "steps": RunCaps(max_steps=2, max_tool_calls=LOOSE),
    "llm_calls": RunCaps(max_llm_calls=2, max_steps=LOOSE, max_tool_calls=LOOSE),
    "tool_calls": RunCaps(max_tool_calls=2, max_steps=LOOSE),
    "tokens": RunCaps(max_tokens=30, max_steps=LOOSE, max_llm_calls=LOOSE, max_tool_calls=LOOSE),
    "cost": RunCaps(
        max_cost_usd=0.0015, max_steps=LOOSE, max_llm_calls=LOOSE, max_tool_calls=LOOSE
    ),
    "wall_time": RunCaps(
        max_wall_seconds=WALL_SECONDS, max_steps=LOOSE, max_llm_calls=LOOSE, max_tool_calls=LOOSE
    ),
}


class _SlowScript(_Script):
    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        await asyncio.sleep(SLOW_REPLY_SECONDS)
        return await super().complete(prompt, max_output_tokens=max_output_tokens)


async def _probe(factory: RuntimeFactory, cap: CapName, caps: RunCaps, workdir: Path) -> bool:
    llm = _SlowScript([LOOP_CALL]) if cap == "wall_time" else _Script([LOOP_CALL])
    runtime = factory(llm, _registry([]), workdir)
    result = await runtime.run(_spec(caps=caps), {"goal": "x"}, run_id=f"cap-{cap}")
    path = workdir / f"cap-{cap}.jsonl"
    records = read_transcript(path) if path.is_file() else []
    closed = bool(records) and records[-1].kind == "final"
    return (result.outcome, result.cap) == ("cap_reached", cap) and closed


async def probe_caps(factory: RuntimeFactory, workdir: Path) -> dict[CapName, bool]:
    """Whether each cap ends a looping run with the typed outcome and a closed transcript."""
    return {cap: await _probe(factory, cap, caps, workdir) for cap, caps in CAP_CASES.items()}
