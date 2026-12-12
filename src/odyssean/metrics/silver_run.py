"""Run the labelling tool over the v0 stage sets and freeze the ones that pass (T76, EXP-016).

`python -m odyssean.metrics.silver_run --stage dedup --max-usd 1.5` labels one stage with two
labellers from different families plus an adjudicator, writes `golden.jsonl` and `manifest.json`
only when every task in the stage reaches kappa >= 0.6, and always writes a `results/labelling.json`
agreement report. The API key is read from `ODYSSEAN_LLM_API_KEY` (never from a file, never
printed). Answers are cached, so a stopped or failed run resumes without paying twice.

Model families: Gemini Flash and Gemma (an open-weights family served by the same API) label; the
Gemini Pro adjudicator shares a family with one labeller because only one vendor key exists. Both
labellers coming from one vendor means correlated errors are possible; the manifest, the stage
README and EXP-001 say so.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from odyssean.llm.accounting import BudgetedLLM, LLMBudget
from odyssean.llm.protocol import LLMClient, LLMProviderError, LLMResponse
from odyssean.metrics.agreement import Agreement, ModelSpec, write_manifest
from odyssean.metrics.golden import GoldenItem, LabelQuality, Provenance, Split
from odyssean.metrics.labelling import (
    LabelCache,
    LabelItem,
    Labeller,
    LabellingReport,
    LabellingResult,
    Participant,
)
from odyssean.metrics.labelling_prompts import LabelTask, template_text
from odyssean.metrics.sanity import render_jsonl
from odyssean.metrics.silver_inputs import location_samples, pair_inputs, silver_postings
from odyssean.metrics.silver_stages import assemble_stage, stage_plan

KEY_ENV: Final = "ODYSSEAN_LLM_API_KEY"
MODELS: Final = {
    "flash": ModelSpec(model_id="gemini-2.5-flash", family="gemini"),
    "gemma": ModelSpec(model_id="gemma-3-27b-it", family="gemma"),
    "pro": ModelSpec(model_id="gemini-2.5-pro", family="gemini"),
}
# USD per million tokens (input, output): list prices as I recall them, to be re-checked; Gemma is
# free-tier on the API, priced at 0 here. Used only for the spend cap and the reported spend.
PRICES: Final = {"flash": (0.30, 2.50), "gemma": (0.0, 0.0), "pro": (1.25, 10.0)}
THINKING: Final = {"flash": 0, "gemma": None, "pro": 128}  # None: the model has no thinking config
MAX_OUTPUT_TOKENS: Final = {"flash": 300, "gemma": 300, "pro": 700}
RETRY_STATUSES: Final = frozenset({429, 500, 503})
MAX_RETRIES: Final = 6
STAGE_SIZES: Final = {"dedup": 400, "attributes": 200, "skills": 200, "normalise": 150}
USD_SHARE: Final = {"flash": 0.4, "gemma": 1.0, "pro": 0.6}  # gemma is unpriced (cost 0)


class PacedClient:
    """Wraps a client with a minimum gap between calls and a retry on 429 or 5xx."""

    enabled = True

    def __init__(self, inner: LLMClient, min_gap_s: float) -> None:
        self.name = inner.name
        self._inner, self._gap = inner, min_gap_s
        self._last = 0.0

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        loop = asyncio.get_running_loop()
        for attempt in range(MAX_RETRIES):
            wait = self._last + self._gap - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = loop.time()
            try:
                return await self._inner.complete(prompt, max_output_tokens=max_output_tokens)
            except LLMProviderError as exc:
                if exc.status_code not in RETRY_STATUSES or attempt == MAX_RETRIES - 1:
                    raise
                await asyncio.sleep(min(60.0, 2.0 ** (attempt + 2)))
        raise AssertionError("unreachable")  # pragma: no cover


class StageReport(BaseModel):
    """What one stage run produced; written to `results/labelling.json`."""

    model_config = ConfigDict(frozen=True)

    stage: str
    frozen: bool
    reason: str
    tasks: dict[str, Agreement | None]
    kappa_min: float | None
    pabak_min: float | None
    items_in: int
    items_out: int
    dropped_low_confidence: int
    spend_usd: float
    families_note: str


@dataclass
class Cast:
    """The three participants with their budgets."""

    first: Participant
    second: Participant
    adjudicator: Participant
    tokens: dict[str, int]


def build_clients(max_usd: float, max_calls: int) -> dict[str, BudgetedLLM]:  # pragma: no cover
    """Real Gemini-API clients, budgeted. Needs the `llm-gemini` extra and `KEY_ENV`."""
    from google import genai

    from odyssean.llm.adapters.gemini import GeminiClient
    from odyssean.llm.adapters.pricing import Pricing

    sdk = genai.Client(api_key=os.environ[KEY_ENV])
    gaps = {"flash": 0.5, "gemma": 4.0, "pro": 3.0}
    clients: dict[str, BudgetedLLM] = {}
    for key, spec in MODELS.items():
        price_in, price_out = PRICES[key]
        raw = GeminiClient(
            model=spec.model_id,
            sdk_client=sdk,
            pricing=Pricing(price_in, price_out),
            thinking_budget=THINKING[key],
        )
        budget = LLMBudget(max_calls=max_calls, max_cost_usd=max_usd * USD_SHARE[key])
        clients[key] = BudgetedLLM(PacedClient(raw, gaps[key]), budget)
    return clients


def _participants(clients: dict[str, BudgetedLLM]) -> tuple[Participant, Participant, Participant]:
    return (
        Participant(MODELS["flash"], clients["flash"]),
        Participant(MODELS["gemma"], clients["gemma"]),
        Participant(MODELS["pro"], clients["pro"]),
    )


async def label_task(
    task: LabelTask,
    items: Sequence[LabelItem],
    clients: dict[str, BudgetedLLM],
    cache: LabelCache,
) -> LabellingResult:
    first, second, adjudicator = _participants(clients)
    labeller = Labeller(
        task, first, second, adjudicator, cache, max_output_tokens=MAX_OUTPUT_TOKENS["pro"]
    )
    return await labeller.run(items)


def _prompts_for_manifest(tasks: Sequence[LabelTask]) -> dict[str, str]:
    """Model id to the concatenated task templates (the manifest hashes one text per model)."""
    texts: dict[str, str] = {}
    for key, spec in MODELS.items():
        role = key == "pro"
        texts[spec.model_id] = "\n---\n".join(
            template_text(t, adjudicator=role) for t in sorted(tasks, key=lambda t: t.name)
        )
    return texts


def freeze_stage(
    stage_dir: Path,
    items: list[GoldenItem],
    tasks: Sequence[LabelTask],
    reports: dict[str, LabellingReport],
    *,
    dropped: int,
) -> tuple[bool, str, float | None, float | None]:
    """Write golden.jsonl and manifest.json if every task passes the kappa floor."""
    if any(r.pending for r in reports.values()):
        return False, "a budget cap stopped the run; rerun with the same cache", None, None
    agreements = {n: r.agreement for n, r in reports.items()}
    missing = [n for n, a in agreements.items() if a is None]
    if missing or not items:
        return False, f"no agreement measured for {', '.join(missing) or 'any task'}", None, None
    kappas = [a.kappa for a in agreements.values() if a is not None]
    pabaks = [a.pabak for a in agreements.values() if a is not None]
    kappa, pabak = min(kappas), min(pabaks)
    if kappa < 0.6:
        weak = [n for n, a in agreements.items() if a is not None and a.kappa < 0.6]
        return False, f"kappa below 0.6 for: {', '.join(sorted(weak))}", kappa, pabak
    stage_dir.mkdir(parents=True, exist_ok=True)
    (stage_dir / "golden.jsonl").write_text(render_jsonl(items), encoding="utf-8", newline="\n")
    write_manifest(
        stage_dir,
        stage=stage_dir.name,
        golden_file="golden.jsonl",
        rubric_version="v1",
        set_version=1,
        labellers=[MODELS["flash"], MODELS["gemma"]],
        adjudicator=MODELS["pro"],
        prompts=_prompts_for_manifest(tasks),
        kappa=kappa,
        pabak=pabak,
        dropped_low_confidence=dropped,
        frozen_on=datetime.now(UTC).date(),
    )
    return True, "frozen", kappa, pabak


def split_for(index: int) -> Split:
    """Alternate dev and held-out so each is half of the set (never tune on held-out)."""
    return Split.HELD_OUT if index % 2 else Split.DEV


def make_golden(
    item_id: str, inputs: dict[str, object], labels: dict[str, object], index: int, *, adj: bool
) -> GoldenItem:
    return GoldenItem(
        item_id=item_id,
        split=split_for(index),
        label_quality=LabelQuality.SILVER_AI,
        provenance=Provenance.SYNTHETIC,
        input=inputs,
        labels=labels,
        adjudicated=adj,
    )


async def run_stage(
    stage: str,
    out_root: Path,
    clients: dict[str, BudgetedLLM],
    cache: LabelCache,
    *,
    size: int,
    seed: int,
) -> StageReport:
    postings = silver_postings(size, seed)
    plan = stage_plan(
        stage,
        postings=postings,
        pairs=pair_inputs(size, seed),
        locations=location_samples(size, seed),
    )
    results: dict[str, LabellingResult] = {}
    reports: dict[str, LabellingReport] = {}
    for name, (task, items) in plan.tasks.items():
        results[name] = await label_task(task, items, clients, cache)
        reports[name] = results[name].report
    golden, dropped = assemble_stage(stage, plan, results, make_golden)
    stage_dir = out_root / stage
    ok, reason, kappa, pabak = freeze_stage(
        stage_dir, golden, [t for t, _ in plan.tasks.values()], reports, dropped=dropped
    )
    spend = sum(u.usage.cost_usd for r in reports.values() for u in r.usage)
    report = StageReport(
        stage=stage,
        frozen=ok,
        reason=reason,
        tasks={n: r.agreement for n, r in reports.items()},
        kappa_min=kappa,
        pabak_min=pabak,
        items_in=sum(len(i) for _, i in plan.tasks.values()),
        items_out=len(golden),
        dropped_low_confidence=dropped,
        spend_usd=round(spend, 4),
        families_note="labellers gemini-2.5-flash and gemma-3-27b-it share one vendor",
    )
    results_dir = stage_dir / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "labelling.json").write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return report


def main(argv: list[str]) -> int:  # pragma: no cover
    parser = argparse.ArgumentParser(prog="silver_run")
    parser.add_argument("--stage", choices=sorted(STAGE_SIZES), required=True)
    parser.add_argument("--out", default="docs/evals")
    parser.add_argument("--cache", default=".odyssean-cache/silver/labels.jsonl")
    parser.add_argument("--max-usd", type=float, required=True)
    parser.add_argument("--max-calls", type=int, default=20000)
    parser.add_argument("--size", type=int, default=None)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    if KEY_ENV not in os.environ:
        sys.stderr.write(f"{KEY_ENV} is not set\n")
        return 2
    clients = build_clients(args.max_usd, args.max_calls)
    size = args.size or STAGE_SIZES[args.stage]
    report = asyncio.run(
        run_stage(
            args.stage,
            Path(args.out),
            clients,
            LabelCache(Path(args.cache)),
            size=size,
            seed=args.seed,
        )
    )
    sys.stdout.write(
        f"{report.stage}: frozen={report.frozen} {report.reason} "
        f"kappa_min={report.kappa_min} spend_usd={report.spend_usd}\n"
    )
    return 0 if report.frozen else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
